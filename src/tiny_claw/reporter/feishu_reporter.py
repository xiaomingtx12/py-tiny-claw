from __future__ import annotations

import json
import logging
import threading
from typing import Any

import lark_oapi as lark
from lark_oapi.api.im.v1 import (
    CreateMessageRequest,
    CreateMessageRequestBody,
    UpdateMessageRequest,
    UpdateMessageRequestBody,
)

from tiny_claw.reporter.base import Reporter

logger = logging.getLogger(__name__)


class FeishuReporter(Reporter):
    """飞书 Reporter：将引擎事件通过飞书 OpenAPI 发送到指定会话。

    设计原则：只发送最终回答（on_message），思考过程和工具执行细节
    记录到日志而非推送给用户，避免刷屏影响体验。
    """

    def __init__(self, client: lark.Client, chat_id: str) -> None:
        self._client = client
        self._chat_id = chat_id

    def on_thinking(self) -> None:
        logger.info("模型正在慢思考...")

    def on_tool_call(self, tool_name: str, arguments: dict[str, object]) -> None:
        logger.info("工具调用: %s, 参数=%s", tool_name, arguments)

    def on_tool_result(self, tool_name: str, output: str, is_error: bool) -> None:
        level = logging.WARNING if is_error else logging.INFO
        display = output if len(output) <= 200 else output[:200] + "... (已截断)"
        logger.log(level, "工具结果 (%s): %s", tool_name, display)

    def on_message(self, content: str) -> None:
        self._send_msg(content)

    def _send_msg(self, text: str) -> None:
        content = json.dumps({"text": text}, ensure_ascii=False)
        req = (
            CreateMessageRequest.builder()
            .receive_id_type("chat_id")
            .request_body(
                CreateMessageRequestBody.builder()
                .receive_id(self._chat_id)
                .msg_type("text")
                .content(content)
                .build()
            )
            .build()
        )
        try:
            self._client.im.v1.message.create(req)
        except Exception:
            logger.exception("飞书消息发送失败")

    def finish(self) -> None:
        """结束钩子：默认实现无操作。StreamingFeishuReporter 用它做最后一次 flush。"""


class StreamingFeishuReporter(FeishuReporter):
    """飞书流式 Reporter：先发占位消息，再周期性 PATCH 推进内容。

    行为契约：
    - 第一次 on_message → 创建占位消息 + 启动后台 flush 线程
    - 后续 on_message → 追加缓冲
    - finish() → 强制 flush 一次 + 停止后台线程
    - 占位消息创建失败 → 退化为父类 FeishuReporter 的单次推送
    - PATCH 失败 → 写日志，下一轮 flush 再试
    """

    PLACEHOLDER_TEXT = "⏳ 正在生成..."

    def __init__(
        self,
        client: lark.Client,
        chat_id: str,
        flush_interval: float = 1.5,
    ) -> None:
        super().__init__(client, chat_id)
        self._flush_interval = flush_interval
        self._placeholder_id: str | None = None
        self._buffer: list[str] = []
        self._buffer_lock = threading.Lock()
        self._flush_thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._fallback_mode = False

    def on_message(self, content: str) -> None:
        if self._fallback_mode:
            super().on_message(content)
            return

        if self._placeholder_id is None:
            self._placeholder_id = self._create_placeholder()
            if self._placeholder_id is None:
                # 占位创建失败：退化为单次推送模式
                self._fallback_mode = True
                super().on_message(content)
                return
            self._start_flush_thread()

        with self._buffer_lock:
            self._buffer.append(content)

    def finish(self) -> None:
        if self._fallback_mode or self._placeholder_id is None:
            return
        # 触发后台线程退出
        self._stop_event.set()
        if self._flush_thread is not None:
            self._flush_thread.join(timeout=2.0)
        # 最后一次强制同步 flush（确保占位消息是完整内容）
        self._flush_now()
        print(f"[流式] finish() 完成 message_id={self._placeholder_id}")

    def _create_placeholder(self) -> str | None:
        content = json.dumps({"text": self.PLACEHOLDER_TEXT}, ensure_ascii=False)
        req = (
            CreateMessageRequest.builder()
            .receive_id_type("chat_id")
            .request_body(
                CreateMessageRequestBody.builder()
                .receive_id(self._chat_id)
                .msg_type("text")
                .content(content)
                .build()
            )
            .build()
        )
        try:
            response = self._client.im.v1.message.create(req)
        except Exception:
            logger.exception("飞书占位消息创建失败，flow down to fallback mode")
            return None
        if not response.success():
            logger.warning(
                "飞书占位消息创建失败 code=%s msg=%s",
                response.code,
                response.msg,
            )
            return None
        message_id = getattr(response.data, "message_id", None) if response.data else None
        print(f"[流式] 占位消息已创建 chat_id={self._chat_id} message_id={message_id}")
        return message_id

    def _start_flush_thread(self) -> None:
        if self._flush_thread is not None:
            return
        self._flush_thread = threading.Thread(
            target=self._flush_loop,
            daemon=True,
            name="feishu-streaming-flush",
        )
        self._flush_thread.start()

    def _flush_loop(self) -> None:
        while not self._stop_event.is_set():
            # 用 Event.wait 做可中断 sleep；超时即触发一次 flush
            if self._stop_event.wait(self._flush_interval):
                break
            self._flush_now()

    def _flush_now(self) -> None:
        if self._placeholder_id is None:
            return
        with self._buffer_lock:
            if not self._buffer:
                return
            content = "".join(self._buffer)
        ok = self._update_message(self._placeholder_id, content)
        if ok:
            print(
                f"[流式] PATCH message_id={self._placeholder_id} "
                f"长度={len(content)} 内容预览={content[:40]!r}"
            )

    def _update_message(self, message_id: str, text: str) -> bool:
        content = json.dumps({"text": text}, ensure_ascii=False)
        req = (
            UpdateMessageRequest.builder()
            .message_id(message_id)
            .request_body(
                UpdateMessageRequestBody.builder()
                .msg_type("text")
                .content(content)
                .build()
            )
            .build()
        )
        try:
            response = self._client.im.v1.message.update(req)
            if not response.success():
                logger.warning(
                    "飞书消息 PATCH 失败 code=%s msg=%s", response.code, response.msg
                )
                return False
            return True
        except Exception:
            logger.exception("飞书消息 PATCH 异常")
            return False
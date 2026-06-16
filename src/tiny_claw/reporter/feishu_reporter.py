from __future__ import annotations

import json
import logging

import lark_oapi as lark
from lark_oapi.api.im.v1 import CreateMessageRequest, CreateMessageRequestBody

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

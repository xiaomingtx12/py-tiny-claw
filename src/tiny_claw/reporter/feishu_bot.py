from __future__ import annotations

import json
import logging
import os
import re
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from pathlib import Path
from queue import Queue
from threading import Lock
from typing import Any

import lark_oapi as lark
from fastapi import FastAPI, Request
from lark_oapi.api.im.v1 import P2ImMessageReceiveV1
from lark_oapi.ws import Client as WsClient

from tiny_claw.engine import AgentEngine
from tiny_claw.reporter.feishu_reporter import FeishuReporter
from tiny_claw.schema import Message, Role
from tiny_claw.session import Session

logger = logging.getLogger(__name__)


class _SessionQueue:
    """每个 chat_id 对应一个队列，保证消息串行处理 + 维护对话记忆。

    设计说明：
    - FeishuBot 全局持有一个工作区（work_dir），所有 chat 共享同一个工作区
    - 每个 chat 拥有独立的 Session，维护自己的历史对话
    - 每个 chat 的消息串行处理，防止并发读写 Session
    - 2 分钟超时：空闲线程自动退出，不占资源
    """

    def __init__(self, session_id: str, work_dir: Path) -> None:
        self.session_id = session_id
        self.work_dir = work_dir
        self.session = Session(session_id=session_id, work_dir=work_dir)
        self._queue: Queue[tuple[FeishuReporter, str]] = Queue()
        self._running = False
        self._lock = Lock()

    def enqueue(self, engine: AgentEngine, reporter: FeishuReporter, text: str) -> None:
        self._queue.put((reporter, text))
        with self._lock:
            if not self._running:
                self._running = True
            else:
                return  # 已有任务在跑，enqueue 后由当前任务结束时自动取下一项

        self._run_loop(engine)

    def _run_loop(self, engine: AgentEngine) -> None:
        while True:
            try:
                reporter, text = self._queue.get(timeout=120)
            except Exception:
                # 超时：队列空闲超过 2 分钟，退出等待线程
                with self._lock:
                    self._running = False
                return

            try:
                # 将用户输入追加到 Session 记忆中
                self.session.append(Message(role=Role.USER, content=text))
                # 运行一轮 ReAct
                engine.run_once(self.session, reporter=reporter)
            except Exception:
                logger.exception("引擎运行异常")
                reporter._send_msg("❌ Agent 运行异常，请稍后重试。")

            logger.info("会话 %s 任务完成，记忆长度: %d", self.session_id, len(self.session._history))

            if self._queue.empty():
                with self._lock:
                    if self._queue.empty():
                        self._running = False
                        return


class FeishuBot:
    def __init__(self, engine: AgentEngine, work_dir: Path) -> None:
        self._engine = engine
        self._work_dir = work_dir  # 全局工作区，所有 chat 共享
        self._seen_ids: set[str] = set()
        self._executor = ThreadPoolExecutor(max_workers=4)
        self._chat_queues: dict[str, _SessionQueue] = defaultdict(self._create_session_queue)
        self._chat_queues_lock = Lock()

    def _create_session_queue(self) -> _SessionQueue:
        # defaultdict 会把 key 传给工厂，这里不需要，手动创建
        raise RuntimeError("should not reach here")

    # ── Webhook 模式 ────────────────────────────────────────────

    def create_app(self, verify_token: str, encrypt_key: str | None = None) -> FastAPI:
        handler = self._build_handler(verify_token, encrypt_key or "")

        @asynccontextmanager
        async def _lifespan(_app: FastAPI):
            logger.info("🚀 py-tiny-claw 飞书 Webhook 服务已启动")
            yield

        app = FastAPI(lifespan=_lifespan)

        @app.api_route("/webhook/event", methods=["POST"])
        async def webhook(request: Request) -> dict[str, Any]:
            try:
                body = await request.body()
                return handler.do(body)
            except Exception:
                logger.exception("飞书 webhook 异常")
                return {"code": -1, "msg": "internal error"}

        return app

    # ── WebSocket 长连接模式 ─────────────────────────────────────

    def create_ws_client(self, verify_token: str, encrypt_key: str | None = None) -> WsClient:
        """创建 WebSocket 长连接客户端。

        启动后会自动连接飞书服务器，保持长连接，收到消息时通过同一套
        EventDispatcherHandler 分发到 _on_message()。
        """
        handler = self._build_handler(verify_token, encrypt_key or "")

        app_id = os.getenv("FEISHU_APP_ID", "")
        app_secret = os.getenv("FEISHU_APP_SECRET", "")
        if not app_id or not app_secret:
            raise RuntimeError("请设置环境变量 FEISHU_APP_ID 和 FEISHU_APP_SECRET")

        return WsClient(
            app_id=app_id,
            app_secret=app_secret,
            event_handler=handler,
            auto_reconnect=True,
        )

    # ── 共享的事件分发与消息处理 ─────────────────────────────────

    def _build_handler(self, verify_token: str = "", encrypt_key: str = "") -> lark.EventDispatcherHandler:
        return (
            lark.EventDispatcherHandler.builder(verify_token, encrypt_key)
            .register_p2_im_message_receive_v1(self._on_message)
            .build()
        )

    def _on_message(self, data: P2ImMessageReceiveV1) -> None:
        event = data.event
        message_id = event.message.message_id

        if message_id in self._seen_ids:
            return
        self._seen_ids.add(message_id)
        # 防止 set 无限增长，超过 10000 条时清空
        if len(self._seen_ids) > 10000:
            self._seen_ids.clear()

        content_str = event.message.content
        # 解析飞书 JSON 消息体中的 text 字段
        try:
            content_obj = json.loads(content_str)
            text = content_obj.get("text", content_str)
        except json.JSONDecodeError:
            text = content_str

        # 去掉 @机器人 提及
        text = re.sub(r"@\S+", "", text).strip()
        if not text:
            return

        chat_id = event.message.chat_id
        logger.info("收到会话 %s 消息: %s", chat_id, text)

        client = _build_lark_client()
        reporter = FeishuReporter(client, chat_id)

        # 每个 chat 独立的 Session 队列，保证串行、记忆隔离
        with self._chat_queues_lock:
            if chat_id not in self._chat_queues:
                self._chat_queues[chat_id] = _SessionQueue(
                    session_id=f"feishu_{chat_id}",
                    work_dir=self._work_dir,
                )
            queue = self._chat_queues[chat_id]

        self._executor.submit(queue.enqueue, self._engine, reporter, text)


def _build_lark_client() -> lark.Client:
    app_id = os.getenv("FEISHU_APP_ID", "")
    app_secret = os.getenv("FEISHU_APP_SECRET", "")
    if not app_id or not app_secret:
        raise RuntimeError("请设置环境变量 FEISHU_APP_ID 和 FEISHU_APP_SECRET")
    return lark.Client.builder().app_id(app_id).app_secret(app_secret).build()

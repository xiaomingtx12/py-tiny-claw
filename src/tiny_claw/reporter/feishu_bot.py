from __future__ import annotations

import json
import logging
import os
import re
from contextlib import asynccontextmanager
from typing import Any

import lark_oapi as lark
from fastapi import FastAPI, Request
from lark_oapi.api.im.v1 import P2ImMessageReceiveV1
from lark_oapi.ws import Client as WsClient

from tiny_claw.engine import AgentEngine
from tiny_claw.reporter.feishu_reporter import FeishuReporter

logger = logging.getLogger(__name__)


class FeishuBot:
    """飞书机器人：封装事件监听、消息解析与引擎调度。

    支持两种入站模式：
    - Webhook: create_app() → FastAPI HTTP 服务（需要公网 IP / ngrok）
    - WebSocket: create_ws_client() → 长连接（无需公网 IP，本地即可用）
    """

    def __init__(self, engine: AgentEngine) -> None:
        self._engine = engine
        self._seen_ids: set[str] = set()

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

        # 飞书 WebSocket 可能重复推送同一条消息，用 message_id 去重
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
        try:
            self._engine.run(text, reporter=reporter)
        except Exception:
            logger.exception("引擎运行异常")
            reporter._send_msg("❌ Agent 运行异常，请稍后重试。")

        logger.info("会话 %s 任务完成", chat_id)


def _build_lark_client() -> lark.Client:
    app_id = os.getenv("FEISHU_APP_ID", "")
    app_secret = os.getenv("FEISHU_APP_SECRET", "")
    if not app_id or not app_secret:
        raise RuntimeError("请设置环境变量 FEISHU_APP_ID 和 FEISHU_APP_SECRET")
    return lark.Client.builder().app_id(app_id).app_secret(app_secret).build()

from __future__ import annotations

import json
import logging
import os
import re
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from pathlib import Path
from queue import Queue
from threading import Lock
from typing import Any

import lark_oapi as lark
from fastapi import FastAPI, Request
from lark_oapi.api.im.v1 import (
    CreateMessageRequest,
    CreateMessageRequestBody,
    P2ImChatAccessEventBotP2pChatEnteredV1,
    P2ImMessageReceiveV1,
)
from lark_oapi.event.callback.model.p2_card_action_trigger import P2CardActionTrigger
from lark_oapi.ws import Client as WsClient

from tiny_claw.engine import AgentEngine
from tiny_claw.human_in_the_loop import (
    GlobalApprovalMgr,
    set_current_human_channel,
)
from tiny_claw.human_in_the_loop.feishu_human_channel import FeishuHumanChannel
from tiny_claw.reporter.feishu_reporter import StreamingFeishuReporter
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
        self._queue: Queue[tuple[StreamingFeishuReporter, str]] = Queue()
        self._running = False
        self._lock = Lock()

    def enqueue(
        self, engine: AgentEngine, reporter: StreamingFeishuReporter, text: str
    ) -> None:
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
            finally:
                # 不论成功/异常都强制 flush 流式 Reporter（占位消息内容写满）
                reporter.finish()

            _role_counts: dict[str, int] = {}
            for _msg in self.session._history:
                _role_counts[_msg.role.value] = _role_counts.get(_msg.role.value, 0) + 1
            logger.info(
                "会话 %s 任务完成，会话历史 %d 条 (按角色: %s)",
                self.session_id,
                len(self.session._history),
                _role_counts or "{}",
            )

            if self._queue.empty():
                with self._lock:
                    if self._queue.empty():
                        self._running = False
                        return


class FeishuBot:
    def __init__(
        self,
        engine_or_factory,
        work_dir: Path,
    ) -> None:
        """支持两种模式：
        - 传入 AgentEngine 实例（向后兼容）
        - 传入 callable(session) -> AgentEngine（工厂模式，推荐）
        """
        self._work_dir = work_dir
        self._seen_ids: set[str] = set()
        self._executor = ThreadPoolExecutor(max_workers=4)
        self._chat_queues: dict[str, _SessionQueue] = {}
        self._chat_queues_lock = Lock()

        # 判断是 engine 还是 factory：
        # factory 是 callable 且没有 run_once 属性（Engine 有 run_once）
        if callable(engine_or_factory) and not hasattr(engine_or_factory, "run_once"):
            self._factory = engine_or_factory
            self._engine = None
        else:
            self._factory = None
            self._engine = engine_or_factory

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

    def _build_handler(
        self, verify_token: str = "", encrypt_key: str = ""
    ) -> lark.EventDispatcherHandler:
        return (
            lark.EventDispatcherHandler.builder(verify_token, encrypt_key)
            .register_p2_im_message_receive_v1(self._on_message)
            .register_p2_card_action_trigger(self._on_card_action)
            .register_p2_im_chat_access_event_bot_p2p_chat_entered_v1(
                self._on_p2p_chat_entered
            )
            .build()
        )

    def _on_p2p_chat_entered(
        self, data: P2ImChatAccessEventBotP2pChatEnteredV1
    ) -> None:
        """用户首次进入机器人单聊 → 发送欢迎卡片。

        行为契约：
        - 事件本身就是 p2p 专用（chat_type 字段不存在），直接发卡片
        - 失败写日志，不抛异常
        - 不阻塞消息入队（事件处理函数本身就在 SDK 工作线程里）
        """
        try:
            chat_id = data.event.chat_id
            client = _build_lark_client()
            content = json.dumps(_build_welcome_card(), ensure_ascii=False)
            req = (
                CreateMessageRequest.builder()
                .receive_id_type("chat_id")
                .request_body(
                    CreateMessageRequestBody.builder()
                    .receive_id(chat_id)
                    .msg_type("interactive")
                    .content(content)
                    .build()
                )
                .build()
            )
            response = client.im.v1.message.create(req)
            if not response.success():
                logger.warning(
                    "欢迎卡片发送失败 chat_id=%s code=%s msg=%s",
                    chat_id,
                    response.code,
                    response.msg,
                )
        except Exception:
            logger.exception("处理 p2p 进入事件异常")

    def _on_card_action(self, data: P2CardActionTrigger) -> None:
        """卡片按钮点击回调：分发到 ApprovalManager.resolve()。

        卡片 JSON 由 build_approval_card 生成，按钮 action.value 带 action+task_id；
        这里负责解析并路由到 resolve。
        """
        try:
            action = data.event.action
            value = action.value or {}
            action_name = value.get("action")
            task_id = value.get("task_id")
            if not action_name or not task_id:
                logger.warning("卡片回调缺字段: value=%s", value)
                return

            if action_name == "approve":
                GlobalApprovalMgr.resolve(task_id, True, "飞书卡片审批通过")
            elif action_name == "reject":
                GlobalApprovalMgr.resolve(task_id, False, "飞书卡片审批被拒")
            else:
                logger.warning("未知卡片 action: %s", action_name)
        except Exception:
            logger.exception("处理卡片回调异常")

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
        reporter = StreamingFeishuReporter(client, chat_id)
        # 注入飞书卡片审批通道，让 Middleware 拦截时走交互卡片而非文本命令
        set_current_human_channel(FeishuHumanChannel(client, chat_id))

        # 每个 chat 独立的 Session 队列，保证串行、记忆隔离
        with self._chat_queues_lock:
            if chat_id not in self._chat_queues:
                self._chat_queues[chat_id] = _SessionQueue(
                    session_id=f"feishu_{chat_id}",
                    work_dir=self._work_dir,
                )
            queue = self._chat_queues[chat_id]

        # 工厂模式：每个 chat 动态创建专属 Engine（带隔离的 CostTracker）
        if self._factory is not None:
            engine = self._factory(queue.session)
        else:
            engine = self._engine

        self._executor.submit(queue.enqueue, engine, reporter, text)


def _build_lark_client() -> lark.Client:
    app_id = os.getenv("FEISHU_APP_ID", "")
    app_secret = os.getenv("FEISHU_APP_SECRET", "")
    if not app_id or not app_secret:
        raise RuntimeError("请设置环境变量 FEISHU_APP_ID 和 FEISHU_APP_SECRET")
    return lark.Client.builder().app_id(app_id).app_secret(app_secret).build()


def _build_welcome_card() -> dict:
    """构造欢迎卡片：用户首次进入机器人单聊时推送。

    静态内容，无按钮——目的只是给用户一个"机器人在线 + 能干啥"的提示。
    """
    return {
        "config": {"wide_screen_mode": True},
        "header": {
            "title": {"tag": "plain_text", "content": "👋 你好，我是 py-tiny-claw"},
            "template": "blue",
        },
        "elements": [
            {
                "tag": "div",
                "text": {
                    "tag": "lark_md",
                    "content": (
                        "**我能做什么**\n"
                        "- 读取、列出、搜索项目里的文件\n"
                        "- 改代码、跑命令\n"
                        "- 危险操作会自动弹卡片请审批\n\n"
                        "**怎么用**\n"
                        "直接在对话框里告诉我任务就行，例如：\n"
                        "> 帮我列出当前目录的所有 Python 文件\n\n"
                        "**提示**\n"
                        "回答会**流式**显示，不用等我跑完。"
                    ),
                },
            },
        ],
    }

"""飞书流式 Reporter 单测 + FeishuHumanChannel 卡片审批单测。

参考 docs/23-feishu-streaming-and-card-approval.md。

设计：
- 用 fake_lark_client 替换真实 lark.Client，捕获 create / update 调用
- 不依赖 lark SDK 真实调用，纯函数式 + 状态断言
- Streaming 涉及后台线程：用极小 flush_interval 让测试快速通过
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from tiny_claw.human_in_the_loop import GlobalApprovalMgr
from tiny_claw.human_in_the_loop.feishu_human_channel import (
    FeishuHumanChannel,
    build_approval_card,
)
from tiny_claw.reporter.feishu_reporter import (
    FeishuReporter,
    StreamingFeishuReporter,
)
from tiny_claw.schema import ToolCall


# ============== 假 Client 工厂 ==============


class _FakeLarkResponse:
    def __init__(self, success: bool = True, data: Any = None, code: int = 0, msg: str = ""):
        self._success = success
        self.data = data
        self.code = code
        self.msg = msg

    def success(self) -> bool:
        return self._success

    def get_log_id(self):
        return "fake-log-id"


class _FakeMessageResource:
    """捕获 create / update 调用并返回预设响应。"""

    def __init__(self, create_response: _FakeLarkResponse | None = None) -> None:
        self.create_calls: list[Any] = []
        self.update_calls: list[Any] = []
        self._create_response = create_response or _FakeLarkResponse(
            success=True, data=MagicMock(message_id="placeholder_001")
        )
        self._next_update_response: _FakeLarkResponse | None = None

    def create(self, req: Any) -> _FakeLarkResponse:
        self.create_calls.append(req)
        return self._create_response

    def update(self, req: Any) -> _FakeLarkResponse:
        self.update_calls.append(req)
        return self._next_update_response or _FakeLarkResponse(success=True)


class _FakeImV1:
    def __init__(self, msg: _FakeMessageResource) -> None:
        self.message = msg


class FakeLarkClient:
    def __init__(self, create_response: _FakeLarkResponse | None = None) -> None:
        self._msg = _FakeMessageResource(create_response=create_response)
        self.im = MagicMock()
        self.im.v1 = _FakeImV1(self._msg)

    @property
    def create_calls(self) -> list[Any]:
        return self._msg.create_calls

    @property
    def update_calls(self) -> list[Any]:
        return self._msg.update_calls

    @property
    def message_resource(self) -> _FakeMessageResource:
        return self._msg


# ============== StreamingFeishuReporter 测试 ==============


def test_streaming_reporter_creates_placeholder_once() -> None:
    client = FakeLarkClient()
    reporter = StreamingFeishuReporter(client, "chat_x", flush_interval=0.05)

    reporter.on_message("第一段 ")
    reporter.on_message("第二段")
    reporter.finish()

    # 1) create 只调一次
    assert len(client.create_calls) == 1
    # 2) update 至少调一次（finish 强制 flush）
    assert len(client.update_calls) >= 1
    # 3) update 的 message_id 来自 create 返回的占位 ID
    first_update = client.update_calls[0]
    assert first_update.message_id == "placeholder_001"


def test_streaming_reporter_appends_to_buffer() -> None:
    client = FakeLarkClient()
    reporter = StreamingFeishuReporter(client, "chat_x", flush_interval=0.05)

    reporter.on_message("Hello ")
    reporter.on_message("World")
    reporter.finish()

    # 最后一次 update 的 content 应当拼接全部片段
    last_update = client.update_calls[-1]
    body = last_update.request_body
    payload = json.loads(body.content)
    assert payload["text"] == "Hello World"


def test_streaming_reporter_finish_flushes_full_content() -> None:
    client = FakeLarkClient()
    reporter = StreamingFeishuReporter(client, "chat_x", flush_interval=0.05)

    reporter.on_message("A")
    reporter.on_message("B")
    reporter.on_message("C")
    reporter.finish()

    last_update = client.update_calls[-1]
    payload = json.loads(last_update.request_body.content)
    assert payload["text"] == "ABC"


def test_streaming_reporter_placeholder_creation_failure_falls_back() -> None:
    # 模拟 create 失败：返回 success=False
    fail_resp = _FakeLarkResponse(success=False, code=999, msg="boom")
    client = FakeLarkClient(create_response=fail_resp)
    reporter = StreamingFeishuReporter(client, "chat_x", flush_interval=0.05)

    reporter.on_message("X")
    reporter.on_message("Y")
    reporter.finish()

    # fallback 模式：每次 on_message 都走父类单次推送 → 2 次 on_message = 2 次 create
    # 加上占位失败那一次 = 3 次
    assert len(client.create_calls) == 3
    # update 一次都没有（fallback 模式不走 PATCH）
    assert len(client.update_calls) == 0


def test_streaming_reporter_flush_interval_patches_periodically() -> None:
    client = FakeLarkClient()
    reporter = StreamingFeishuReporter(client, "chat_x", flush_interval=0.05)

    reporter.on_message("first ")
    # 等 200ms 让后台线程 flush 几次
    time.sleep(0.2)
    reporter.on_message("second")
    time.sleep(0.2)
    reporter.finish()

    # 后台线程 + finish 应该让 update 至少 2 次（周期性 flush + finish 强制 flush）
    assert len(client.update_calls) >= 2


def test_streaming_reporter_update_failure_does_not_raise() -> None:
    client = FakeLarkClient()
    client.message_resource._next_update_response = _FakeLarkResponse(
        success=False, code=429, msg="rate limit"
    )
    reporter = StreamingFeishuReporter(client, "chat_x", flush_interval=0.01)

    # 不应当抛异常
    reporter.on_message("X")
    time.sleep(0.05)
    reporter.finish()

    # flush 失败但 update_calls 仍记录了调用
    assert len(client.update_calls) >= 1


# ============== FeishuHumanChannel 测试 ==============


def test_build_approval_card_structure() -> None:
    card = build_approval_card("task_abc", "bash", {"command": "rm -rf /tmp/x"})

    assert card["header"]["title"]["content"] == "⚠️ 需要审批"
    # 确认有两个按钮
    actions = card["elements"][-1]["actions"]
    assert len(actions) == 2
    # 确认按钮 value 带 action + task_id
    approve_btn = actions[0]
    reject_btn = actions[1]
    assert approve_btn["value"]["action"] == "approve"
    assert approve_btn["value"]["task_id"] == "task_abc"
    assert reject_btn["value"]["action"] == "reject"
    assert reject_btn["value"]["task_id"] == "task_abc"


def test_feishu_human_channel_sends_approval_card() -> None:
    client = FakeLarkClient()
    channel = FeishuHumanChannel(client, "chat_x")

    channel.send_approval_request("task_xyz", "bash", {"command": "ls"})

    assert len(client.create_calls) == 1
    payload = json.loads(client.create_calls[0].request_body.content)
    assert payload["elements"][-1]["actions"][0]["value"]["task_id"] == "task_xyz"


def test_feishu_human_channel_send_failure_does_not_raise() -> None:
    client = FakeLarkClient(create_response=_FakeLarkResponse(success=False))
    channel = FeishuHumanChannel(client, "chat_x")

    # 不应当抛异常
    channel.send_approval_request("task_y", "bash", {"command": "x"})


# ============== FeishuBot._on_card_action 桥接测试 ==============


def _make_card_action_data(action: str, task_id: str) -> Any:
    """构造 P2CardActionTrigger 的最小可用 mock（结构由 _on_card_action 访问路径决定）。"""
    data = MagicMock()
    data.event.action.value = {"action": action, "task_id": task_id}
    return data


def test_feishu_bot_card_action_approve_resolves() -> None:
    from tiny_claw.reporter.feishu_bot import FeishuBot

    # 用一个不会真起 Engine 的 stub
    bot = FeishuBot.__new__(FeishuBot)
    bot._on_card_action(_make_card_action_data("approve", "task_approve_1"))

    # resolve 了一个不存在的 task_id 应该返回 False，不抛异常
    # 这里只验证不抛异常 + 不污染全局状态
    assert GlobalApprovalMgr.pending_count() == 0


def test_feishu_bot_card_action_reject_resolves() -> None:
    from tiny_claw.reporter.feishu_bot import FeishuBot

    bot = FeishuBot.__new__(FeishuBot)
    bot._on_card_action(_make_card_action_data("reject", "task_reject_1"))

    assert GlobalApprovalMgr.pending_count() == 0


def test_feishu_bot_card_action_unknown_value_no_op() -> None:
    from tiny_claw.reporter.feishu_bot import FeishuBot

    bot = FeishuBot.__new__(FeishuBot)
    # 缺 task_id
    data = MagicMock()
    data.event.action.value = {"action": "approve"}
    bot._on_card_action(data)

    # 未知 action
    bot._on_card_action(_make_card_action_data("garbage", "task_x"))


def test_feishu_bot_card_action_approve_unblocks_pending_waiter() -> None:
    """端到端：worker 阻塞等审批，模拟用户在飞书卡片上点 Approve，验证 unblock."""
    from tiny_claw.reporter.feishu_bot import FeishuBot

    bot = FeishuBot.__new__(FeishuBot)

    task_id = "task_e2e_1"
    captured: dict[str, Any] = {}

    def worker() -> None:
        call = ToolCall(id=task_id, name="bash", arguments={"command": "rm -rf /tmp/x"})
        allowed, reason = GlobalApprovalMgr.wait_for_approval(call, MagicMock())
        captured["allowed"] = allowed
        captured["reason"] = reason

    t = threading.Thread(target=worker, daemon=True)
    t.start()
    time.sleep(0.1)
    assert GlobalApprovalMgr.pending_count() == 1

    # 模拟用户在飞书卡片上点 Approve
    bot._on_card_action(_make_card_action_data("approve", task_id))

    t.join(timeout=2)
    assert captured.get("allowed") is True
    assert "飞书卡片审批通过" in captured.get("reason", "")


# ============== 欢迎卡片测试 ==============


def _make_p2p_chat_entered_data(chat_id: str) -> Any:
    """P2ImChatAccessEventBotP2pChatEnteredV1Data 只含 chat_id + operator_id，
    没有 chat_type 字段（事件本身就是 p2p 专用）。"""
    data = MagicMock()
    data.event.chat_id = chat_id
    return data


def test_feishu_bot_p2p_chat_entered_sends_welcome_card(monkeypatch) -> None:
    from tiny_claw.reporter import feishu_bot as feishu_bot_mod
    from tiny_claw.reporter.feishu_bot import FeishuBot

    client = FakeLarkClient()
    monkeypatch.setattr(feishu_bot_mod, "_build_lark_client", lambda: client)

    bot = FeishuBot.__new__(FeishuBot)
    bot._on_p2p_chat_entered(_make_p2p_chat_entered_data("chat_welcome_1"))

    assert len(client.create_calls) == 1
    payload = json.loads(client.create_calls[0].request_body.content)
    assert payload["header"]["title"]["content"].startswith("👋")
    assert "我能做什么" in payload["elements"][0]["text"]["content"]


def test_feishu_bot_p2p_chat_entered_failure_does_not_raise(monkeypatch) -> None:
    """卡片发送失败不抛异常（吞掉，记日志）。"""
    from tiny_claw.reporter import feishu_bot as feishu_bot_mod
    from tiny_claw.reporter.feishu_bot import FeishuBot

    client = FakeLarkClient(create_response=_FakeLarkResponse(success=False))
    monkeypatch.setattr(feishu_bot_mod, "_build_lark_client", lambda: client)

    bot = FeishuBot.__new__(FeishuBot)
    # 不应当抛异常
    bot._on_p2p_chat_entered(_make_p2p_chat_entered_data("chat_x"))


def test_welcome_card_structure() -> None:
    from tiny_claw.reporter.feishu_bot import _build_welcome_card

    card = _build_welcome_card()
    assert card["header"]["title"]["content"].startswith("👋")
    assert len(card["elements"]) >= 1
    # 至少含一个 markdown 元素
    md_elements = [e for e in card["elements"] if e.get("tag") == "div"]
    assert any("lark_md" in str(e.get("text", {}).get("tag", "")) for e in md_elements)


# ============== 默认 rm 规则测试 ==============


def test_default_rule_rm_plain_file_asks_approval() -> None:
    """任何 rm 命令（不带 -rf）应当触发审批，不再静默放行。"""
    from tiny_claw.schema import ASK
    from tiny_claw.human_in_the_loop import is_dangerous_command

    assert is_dangerous_command("bash", {"command": "rm b.txt"}) == ASK
    assert is_dangerous_command("bash", {"command": "rm -i b.txt"}) == ASK


def test_default_rule_rm_rf_still_denied() -> None:
    """rm -rf / rm -f 仍走 DENY 黑名单（不送审批，直接拦截）。"""
    from tiny_claw.schema import DENY
    from tiny_claw.human_in_the_loop import is_dangerous_command

    assert is_dangerous_command("bash", {"command": "rm -rf /tmp/x"}) == DENY
    assert is_dangerous_command("bash", {"command": "rm -f /tmp/y"}) == DENY


# ============== WorkingMemory 孤儿 ToolResult 截断测试 ==============


def test_get_working_memory_drops_orphan_tool_result_with_role_tool() -> None:
    """截断边界恰好是 role=TOOL 的 ToolResult 时，必须丢弃，否则 DeepSeek 400。

    参考 docs/bugs/2026-06-17-tool-message-role.md + 2026-06-18 飞书死循环复现。
    """
    from tiny_claw.session import Session
    from tiny_claw.schema import Message, Role, ToolCall

    sess = Session(session_id="orphan_test", work_dir=Path("."))
    # 模拟历史：早期一堆不相关消息 + 一条 assistant(tool_calls) + 5 条 tool result
    for i in range(10):
        sess.append(Message(role=Role.USER, content=f"old user msg {i}"))
    sess.append(
        Message(
            role=Role.ASSISTANT,
            content="",
            tool_calls=[ToolCall(id="call_x", name="bash", arguments={"command": "ls"})],
        )
    )
    for i in range(5):
        sess.append(
            Message(
                role=Role.TOOL,
                content=f"tool result {i}",
                tool_call_id="call_x",
            )
        )

    # limit=5 时从后往前 5 条全是 tool result → 第 1 条是 orphan ToolResult
    # 必须被剥掉，否则 DeepSeek 会 400
    mem = sess.get_working_memory(limit=5)
    assert all(m.role != Role.TOOL or m.tool_call_id is None for m in mem) or len(mem) == 0, (
        f"孤儿 TOOL 消息未被剥掉: roles={[m.role for m in mem]}"
    )


def test_get_working_memory_drops_orphan_tool_result_with_role_user() -> None:
    """兼容老数据：role=USER + tool_call_id 也算孤儿（2026-06-17 修复前的旧数据）。"""
    from tiny_claw.session import Session
    from tiny_claw.schema import Message, Role, ToolCall

    sess = Session(session_id="orphan_test_legacy", work_dir=Path("."))
    for i in range(10):
        sess.append(Message(role=Role.USER, content=f"old user msg {i}"))
    sess.append(
        Message(
            role=Role.ASSISTANT,
            content="",
            tool_calls=[ToolCall(id="call_y", name="bash", arguments={"command": "ls"})],
        )
    )
    for i in range(5):
        sess.append(
            Message(
                role=Role.USER,  # ← 老 bug 用的 role
                content=f"legacy tool result {i}",
                tool_call_id="call_y",
            )
        )

    mem = sess.get_working_memory(limit=5)
    assert all(m.role != Role.USER or m.tool_call_id is None for m in mem) or len(mem) == 0, (
        f"孤儿 USER(tool_call_id) 消息未被剥掉: roles={[m.role for m in mem]}"
    )
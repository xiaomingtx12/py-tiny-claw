"""TUIReporter 单元测试：用 fake app 验证事件触发 → post_message 被正确调用。"""

from __future__ import annotations

import pytest

pytest.importorskip("textual")

from tiny_claw.tui.reporter import (
    AssistantMsg,
    FinishedMsg,
    StepFinishedMsg,
    ThinkingMsg,
    ToolCallMsg,
    ToolResultMsg,
    TUIReporter,
)


class FakeApp:
    """只模拟 Textual App.post_message 接口，验证 TUIReporter 调用契约。"""

    def __init__(self) -> None:
        self.messages: list = []

    def post_message(self, msg) -> None:
        self.messages.append(msg)


def test_on_thinking_posts_thinking_msg():
    app = FakeApp()
    r = TUIReporter(app)
    r.on_thinking()
    assert len(app.messages) == 1
    assert isinstance(app.messages[0], ThinkingMsg)


def test_on_tool_call_posts_tool_call_msg():
    app = FakeApp()
    r = TUIReporter(app)
    r.on_tool_call("read_file", {"path": "README.md"})
    msg = app.messages[0]
    assert isinstance(msg, ToolCallMsg)
    assert msg.tool_name == "read_file"
    assert msg.arguments == {"path": "README.md"}


def test_on_tool_result_posts_tool_result_msg():
    app = FakeApp()
    r = TUIReporter(app)
    r.on_tool_result("bash", "hello", is_error=False)
    msg = app.messages[0]
    assert isinstance(msg, ToolResultMsg)
    assert msg.tool_name == "bash"
    assert msg.output == "hello"
    assert msg.is_error is False


def test_on_message_posts_assistant_msg():
    app = FakeApp()
    r = TUIReporter(app)
    r.on_message("final answer")
    msg = app.messages[0]
    assert isinstance(msg, AssistantMsg)
    assert msg.content == "final answer"


def test_finish_posts_step_and_finished_msgs():
    """finish 应同时发 StepFinishedMsg 和 FinishedMsg（如果当前 span 存在）。"""
    from tiny_claw.observability.trace import end_span, start_span

    app = FakeApp()
    r = TUIReporter(app)

    # 起一个 span，让 _remember_active_span 能记录到
    span = start_span("Active")
    r._remember_active_span()
    end_span(span)

    r.finish()

    types = [type(m).__name__ for m in app.messages]
    assert "StepFinishedMsg" in types
    assert "FinishedMsg" in types
    step_msg = next(m for m in app.messages if isinstance(m, StepFinishedMsg))
    assert step_msg.step == 1
    assert step_msg.active_span_name == "Active"
    finished_msg = next(m for m in app.messages if isinstance(m, FinishedMsg))
    assert finished_msg.span_dict is not None
    assert finished_msg.span_dict["name"] == "Active"


def test_finish_works_without_any_active_span():
    """从未触发过回调就 finish：不应该抛异常；只发 FinishedMsg（无 span_dict）。"""
    app = FakeApp()
    r = TUIReporter(app)
    r.finish()  # 不应抛
    assert len(app.messages) == 1
    msg = app.messages[0]
    assert isinstance(msg, FinishedMsg)
    assert msg.span_dict is None
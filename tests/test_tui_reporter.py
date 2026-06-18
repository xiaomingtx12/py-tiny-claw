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

    # 起一个 span，让 current_span() 有内容
    span = start_span("Test.Span")
    span.end()
    end_span(span)

    # 重新起一个（end_span 后 current 应该清掉）
    span2 = start_span("Active")
    r.finish()
    end_span(span2)

    types = [type(m).__name__ for m in app.messages]
    assert "StepFinishedMsg" in types
    assert "FinishedMsg" in types
    step_msg = next(m for m in app.messages if isinstance(m, StepFinishedMsg))
    assert step_msg.step == 1
    assert step_msg.active_span_name == "Active"
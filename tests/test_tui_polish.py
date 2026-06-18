"""TUI 展示优化回归测试。"""

from __future__ import annotations

import pytest

pytest.importorskip("textual")
pytestmark = pytest.mark.asyncio

from tiny_claw.tui import TUIApp
from tiny_claw.tui.widgets.info_bar import InfoBar


async def test_info_bar_present_and_updates():
    """App 应包含 InfoBar，并能用 update_info 渲染。"""
    app = TUIApp()
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        bar = app.query_one("InfoBar")
        bar.update_info(workspace="D:/proj", provider="anthropic", model="claude-sonnet")
        # 不爆异常即视为通过


async def test_info_bar_shortens_long_path():
    """路径过长时，InfoBar 用 ... 截断。"""
    from tiny_claw.tui.widgets.info_bar import _shorten

    assert _shorten("D:/short", 32) == "D:/short"
    assert _shorten("D:/" + "x" * 60, 32).startswith("...")
    assert len(_shorten("D:/" + "x" * 60, 32)) == 32


async def test_chat_truncates_long_output_with_hint():
    """tool_result 长输出应截断并显示字符数。"""
    from tiny_claw.tui.widgets.chat import ChatLog, OUTPUT_TRUNCATE_LEN

    app = TUIApp()
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        chat = app.query_one("ChatLog")
        long_output = "x" * (OUTPUT_TRUNCATE_LEN + 100)
        chat.write_tool_result("bash", long_output, is_error=False)
        await pilot.pause()
        full = ""
        for line in chat.lines:
            for seg in line:
                full += str(seg.text)
        assert "已截断" in full
        # 应显示总字符数
        assert str(len(long_output)) in full


async def test_chat_tool_call_with_empty_args():
    """tool_call 无参数时显示 () 而不是 {}. """
    app = TUIApp()
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        chat = app.query_one("ChatLog")
        chat.write_tool_call("list_dir", {})
        await pilot.pause()
        full = ""
        for line in chat.lines:
            for seg in line:
                full += str(seg.text)
        assert "list_dir()" in full


async def test_chat_thinking_shows_turn_number():
    """write_thinking(step=N) 应输出 (turn N) 提示。"""
    app = TUIApp()
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        chat = app.query_one("ChatLog")
        chat.write_thinking(step=3)
        await pilot.pause()
        full = ""
        for line in chat.lines:
            for seg in line:
                full += str(seg.text)
        assert "turn 3" in full


async def test_span_icon_for_known_span_names():
    """_span_icon 应对已知 span name 返回非空图标。"""
    from tiny_claw.tui.widgets.trace import _span_icon

    assert _span_icon("Agent.Run") != "📍"
    assert _span_icon("Turn-1") != "📍"
    assert _span_icon("LLM.Thinking") != "📍"
    assert _span_icon("LLM.Action") != "📍"
    assert _span_icon("Unknown.Span") == "📍"
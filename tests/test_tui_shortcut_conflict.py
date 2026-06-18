"""验证 p/m 快捷键 + 输入框字符不冲突。"""

from __future__ import annotations

import pytest

pytest.importorskip("textual")
pytestmark = pytest.mark.asyncio

from tiny_claw.tui import TUIApp


async def test_p_triggers_quick_provider_when_input_unfocused():
    """输入框未聚焦时按 p：应该触发 quick_provider。"""
    app = TUIApp()
    captured: list = []

    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        # 确保焦点不在 PromptInput 上
        chat = app.query_one("ChatLog")
        chat.focus()
        await pilot.pause()

        # monkey-patch action_quick_provider 验证被调用
        called = []
        orig = app.action_quick_provider
        def hook():
            called.append(True)
            return orig()
        app.action_quick_provider = hook

        await pilot.press("p")
        await pilot.pause()
        assert called, "p should have triggered quick_provider"


async def test_p_does_not_trigger_when_input_focused():
    """输入框聚焦时按 p：应该被当作字符，不触发快捷键。"""
    app = TUIApp()
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        # 聚焦到 PromptInput
        from tiny_claw.tui.widgets.input import PromptInput
        app.query_one(PromptInput).focus()
        await pilot.pause()

        called = []
        orig = app.action_quick_provider
        def hook():
            called.append(True)
            return orig()
        app.action_quick_provider = hook

        await pilot.press("p")
        await pilot.pause()
        assert not called, "p should NOT trigger when input focused"


async def test_input_can_contain_p_char():
    """输入框聚焦时，p / m 字符应能正常输入到 textarea。"""
    app = TUIApp()
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        from tiny_claw.tui.widgets.input import PromptInput
        inp = app.query_one(PromptInput)
        inp.focus()
        await pilot.pause()
        await pilot.press("m")
        await pilot.pause()
        await pilot.press("a")
        await pilot.pause()
        await pilot.press("i")
        await pilot.pause()
        await pilot.press("n")
        await pilot.pause()
        assert "main" in inp.text
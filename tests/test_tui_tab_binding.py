"""Tab 快捷键回归测试。"""

from __future__ import annotations

import pytest

pytest.importorskip("textual")
pytestmark = pytest.mark.asyncio

from tiny_claw.tui import TUIApp
from tiny_claw.tui.widgets.input import PromptInput


async def test_tab_triggers_settings_when_input_unfocused():
    """输入框未聚焦时按 Tab：弹出 SettingsScreen。"""
    app = TUIApp()
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        app.query_one("ChatLog").focus()
        await pilot.pause()
        await pilot.press("tab")
        await pilot.pause()
        # SettingsScreen 应该被 push（screen stack 长度 > 1）
        assert len(app.screen_stack) > 1


async def test_tab_in_textarea_keeps_focus_when_input_focused():
    """输入框聚焦时按 Tab：保留焦点（不打开 settings）。"""
    app = TUIApp()
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        inp = app.query_one(PromptInput)
        inp.focus()
        await pilot.pause()
        await pilot.press("tab")
        await pilot.pause()
        # 没有新 screen 被 push
        assert len(app.screen_stack) == 1
        # 焦点仍在输入框
        assert app.focused is inp
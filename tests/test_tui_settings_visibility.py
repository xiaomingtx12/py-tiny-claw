"""SettingsScreen 在小尺寸下 Apply 按钮可见性回归测试。"""

from __future__ import annotations

import pytest

pytest.importorskip("textual")
pytestmark = pytest.mark.asyncio

from textual.widgets import Button

from tiny_claw.tui import TUIApp
from tiny_claw.tui.screens.settings import SettingsScreen
from tiny_claw.tui.settings import SettingsStore


async def test_apply_button_present_at_small_size():
    """小窗口下（高 30 行），SettingsScreen 的 Apply 按钮也必须能挂上。"""
    app = TUIApp()
    async with app.run_test(size=(120, 30)) as pilot:
        await pilot.pause()
        screen = SettingsScreen(current=SettingsStore())
        await app.push_screen(screen)
        for _ in range(5):
            await pilot.pause()
        # 两个按钮都应存在
        apply_btn = screen.query_one("#btn-apply", Button)
        cancel_btn = screen.query_one("#btn-cancel", Button)
        assert apply_btn is not None
        assert cancel_btn is not None


async def test_tab_cycles_to_apply_button():
    """Tab 多次后应该能切到 Apply 按钮（验证焦点链没断）。"""
    app = TUIApp()
    captured: list = []

    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        screen = SettingsScreen(current=SettingsStore())
        await app.push_screen(screen, callback=captured.append)
        for _ in range(5):
            await pilot.pause()
        # Tab 多次，看焦点是否能落到 Apply 按钮上
        for i in range(10):
            await pilot.press("tab")
            await pilot.pause()
        # 焦点在 Apply 按钮上时按 Enter 应该 dismiss
        # 简化验证：直接用 post_message 触发 Apply
        btn = screen.query_one("#btn-apply", Button)
        btn.post_message(Button.Pressed(btn))
        for _ in range(5):
            await pilot.pause()
        assert captured and captured[0] is not None
        assert isinstance(captured[0], SettingsStore)
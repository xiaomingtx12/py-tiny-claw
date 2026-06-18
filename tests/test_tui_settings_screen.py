"""Settings Screen 单元测试。"""

from __future__ import annotations

import pytest

pytest.importorskip("textual")
pytestmark = pytest.mark.asyncio

from tiny_claw.tui import TUIApp
from tiny_claw.tui.screens.settings import SettingsScreen
from tiny_claw.tui.settings import SettingsStore


async def test_settings_screen_compose():
    """弹层应该能 compose 出所有字段。"""
    app = TUIApp()
    async with app.run_test() as pilot:
        await pilot.pause()
        await app.push_screen(SettingsScreen(current=SettingsStore()))
        await pilot.pause()
        assert app.query("SettingsScreen") is not None
        assert app.query("Input") is not None
        assert app.query("Select") is not None
        assert app.query("Switch") is not None
        assert app.query("#btn-apply") is not None
        assert app.query("#btn-cancel") is not None


async def test_settings_screen_initial_values_reflect_current():
    """弹层打开后，表单字段应该用当前 settings 初始化。"""
    from textual.widgets import Input, Select, Switch

    app = TUIApp()
    async with app.run_test() as pilot:
        await pilot.pause()
        current = SettingsStore(
            workspace="/tmp/proj",
            provider="anthropic",
            model="claude-sonnet-4-6",
            max_steps=42,
            stream=False,
        )
        screen = SettingsScreen(current=current)
        await app.push_screen(screen)
        for _ in range(5):
            await pilot.pause()
        # 从 screen 自身查询（modal 是独立 DOM）
        assert screen.query_one("#f-workspace", Input).value == "/tmp/proj"
        assert screen.query_one("#f-provider", Select).value == "anthropic"
        assert screen.query_one("#f-model", Input).value == "claude-sonnet-4-6"
        assert screen.query_one("#f-max-steps", Input).value == "42"
        assert screen.query_one("#f-stream", Switch).value is False


async def test_settings_screen_apply_returns_new_settings():
    """按 Apply 应该 dismiss 一个新的 SettingsStore 实例。"""
    from textual.widgets import Button, Input

    app = TUIApp()
    captured: list = []

    async with app.run_test() as pilot:
        await pilot.pause()
        screen = SettingsScreen(current=SettingsStore(workspace="."))
        await app.push_screen(screen, callback=captured.append)
        for _ in range(5):
            await pilot.pause()
        screen.query_one("#f-workspace", Input).value = "/new/proj"
        # 直接触发 Button.Pressed 消息（避开 pilot.click 在 modal 上的渲染问题）
        btn = screen.query_one("#btn-apply", Button)
        btn.post_message(Button.Pressed(btn))
        for _ in range(20):
            await pilot.pause()

    assert len(captured) == 1, f"captured={captured}"
    assert captured[0] is not None
    assert captured[0].workspace == "/new/proj"


async def test_settings_screen_cancel_dismiss_none():
    """按 Cancel 应该 dismiss None。"""
    from textual.widgets import Button

    app = TUIApp()
    captured: list = ["sentinel"]

    async with app.run_test() as pilot:
        await pilot.pause()
        screen = SettingsScreen(current=SettingsStore(workspace="."))
        await app.push_screen(screen, callback=captured.append)
        for _ in range(5):
            await pilot.pause()
        btn = screen.query_one("#btn-cancel", Button)
        btn.post_message(Button.Pressed(btn))
        for _ in range(20):
            await pilot.pause()

    assert captured[-1] is None
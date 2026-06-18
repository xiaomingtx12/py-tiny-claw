"""QuickSwitchScreen 单元测试。"""

from __future__ import annotations

import pytest

pytest.importorskip("textual")
pytestmark = pytest.mark.asyncio

from textual.widgets import Input

from tiny_claw.tui.screens.quick_switch import QuickSwitchScreen


async def test_quick_switch_compose():
    app = None
    from tiny_claw.tui import TUIApp

    app = TUIApp()
    async with app.run_test() as pilot:
        await pilot.pause()
        screen = QuickSwitchScreen(title="切换 Provider", current="mock")
        await app.push_screen(screen)
        for _ in range(5):
            await pilot.pause()
        assert screen.query_one("#qs-input", Input) is not None


async def test_quick_switch_submit_returns_value():
    from tiny_claw.tui import TUIApp

    app = TUIApp()
    captured: list = []
    async with app.run_test() as pilot:
        await pilot.pause()
        screen = QuickSwitchScreen(title="切换 Provider", current="mock")
        await app.push_screen(screen, callback=captured.append)
        for _ in range(5):
            await pilot.pause()
        inp = screen.query_one("#qs-input", Input)
        inp.value = "anthropic"
        inp.post_message(Input.Submitted(inp, "anthropic"))
        for _ in range(20):
            await pilot.pause()
    assert captured and captured[0] == "anthropic"


async def test_quick_switch_empty_submit_returns_none():
    from tiny_claw.tui import TUIApp

    app = TUIApp()
    captured: list = []
    async with app.run_test() as pilot:
        await pilot.pause()
        screen = QuickSwitchScreen(title="切换 Model", current="")
        await app.push_screen(screen, callback=captured.append)
        for _ in range(5):
            await pilot.pause()
        inp = screen.query_one("#qs-input", Input)
        inp.post_message(Input.Submitted(inp, ""))
        for _ in range(20):
            await pilot.pause()
    assert captured and captured[0] is None
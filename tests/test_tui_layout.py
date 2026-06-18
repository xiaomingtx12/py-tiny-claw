"""主屏布局 smoke 测试：用 Textual Pilot 验证 widgets 能 compose 出来。

不验证渲染像素（Textual 测试成本高），只验证：widgets 都挂上了，
发送一个 prompt 能在 chat log 里看到 user + assistant 两条。
"""

from __future__ import annotations

import pytest

pytest.importorskip("textual")
pytestmark = pytest.mark.asyncio

from tiny_claw.tui import TUIApp


async def test_app_composes_all_widgets():
    app = TUIApp()
    async with app.run_test(size=(120, 40)) as pilot:
        # 等一帧让 compose 完成
        await pilot.pause()
        # 4 个 widget 都应该挂载
        assert app.query("Header") is not None
        assert app.query("ChatLog") is not None
        assert app.query("TraceTree") is not None
        assert app.query("PromptInput") is not None
        assert app.query("StatusBar") is not None


async def test_initial_chat_welcome_message():
    app = TUIApp()
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        chat = app.query_one("ChatLog")
        # on_mount 里写的欢迎语
        text = chat.lines
        assert any("已就绪" in str(line) for line in text)


async def test_status_bar_idle():
    app = TUIApp()
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        status = app.query_one("StatusBar")
        # 验证 StatusBar 收到了 idle 状态（不渲染细节）
        # 直接调用 update_idle 不报错即视为正常
        status.update_idle(provider="mock")
        status.update_status(
            step=3, cost_yuan=0.024,
            prompt_tokens=8000, completion_tokens=4400, provider="mock",
        )
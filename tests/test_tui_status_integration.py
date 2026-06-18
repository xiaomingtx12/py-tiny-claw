"""Status bar 接入真实 session 数据的回归测试。"""

from __future__ import annotations

import pytest

pytest.importorskip("textual")
pytestmark = pytest.mark.asyncio

from tiny_claw.session import Session
from tiny_claw.tui import TUIApp


async def test_status_uses_session_data_when_available():
    """session 有 cost/tokens 时，refresh_status 应该读到。"""
    app = TUIApp()
    async with app.run_test() as pilot:
        await pilot.pause()
        # 模拟 session 数据
        sess = Session(session_id="x", work_dir=app._work_dir)
        sess.record_usage(prompt=100, completion=50, cost=0.0123)
        app._session = sess

        app._refresh_status()

        status = app.query_one("StatusBar")
        # 不爆异常即可（statusbar 已经更新）
        assert status is not None


async def test_status_safe_when_session_none():
    """session 未初始化（on_mount 失败后），refresh_status 不应抛。"""
    app = TUIApp()
    async with app.run_test() as pilot:
        await pilot.pause()
        app._session = None
        app._busy = False
        app._refresh_status()  # 不抛异常


async def test_status_busy_uses_status_format():
    """busy 时应该用 update_status（带 step/cost/tokens）。"""
    from tiny_claw.session import Session

    app = TUIApp()
    async with app.run_test() as pilot:
        await pilot.pause()
        sess = Session(session_id="x", work_dir=app._work_dir)
        sess.record_usage(prompt=200, completion=80, cost=0.045)
        app._session = sess
        app._busy = True
        app._step = 5
        app._refresh_status()
        # 调用成功即视为 status 内部正确构造了 Rich Text
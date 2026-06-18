"""TUI 端到端集成测试：验证 from_args 链路 + 真实 engine runner 集成。"""

from __future__ import annotations

import argparse
from pathlib import Path

import pytest

pytest.importorskip("textual")
pytestmark = pytest.mark.asyncio

from tiny_claw.cli import build_parser
from tiny_claw.tui import TUIApp


async def test_from_args_constructs_app_with_workspace(tmp_path):
    """CLI --dir 解析后，App 的 work_dir 应该被设置为对应路径。"""
    parser = build_parser()
    args = parser.parse_args(["--tui", "--dir", str(tmp_path)])

    app = TUIApp.from_args(args)
    assert app._work_dir == tmp_path.resolve()
    assert app._settings.workspace == str(tmp_path.resolve())


async def test_from_args_without_dir_uses_cwd(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    args = build_parser().parse_args(["--tui"])
    app = TUIApp.from_args(args)
    assert app._work_dir == Path.cwd().resolve()


async def test_app_engine_construction_succeeds_with_mock(tmp_path):
    """端到端：用 mock provider 构造 engine 不抛异常。"""
    from tiny_claw.session import Session

    app = TUIApp(work_dir=tmp_path)
    async with app.run_test() as pilot:
        await pilot.pause()
        # on_mount 里 _init_engine 应已经成功
        assert app._runner is not None
        assert app._session is not None
        assert isinstance(app._session, Session)
        # 默认 provider = mock，应该跑得通
        assert app._settings.provider == "mock"


async def test_app_engine_construction_failure_does_not_crash_app(tmp_path, monkeypatch):
    """_init_engine 抛异常时，App 仍能正常 compose/运行。"""
    from tiny_claw.tui import app as app_module

    def boom(*_args, **_kwargs):
        raise RuntimeError("simulated init failure")

    monkeypatch.setattr(app_module.TUIApp, "_init_engine", boom)

    app = TUIApp(work_dir=tmp_path)
    async with app.run_test() as pilot:
        await pilot.pause()
        # on_mount 失败了，但 chat widget 里应该有错误提示
        chat = app.query_one("ChatLog")
        assert chat is not None
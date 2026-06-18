"""Trace widget 渲染回归测试。"""

from __future__ import annotations

import pytest

pytest.importorskip("textual")
pytestmark = pytest.mark.asyncio


async def test_trace_renders_span_dict_after_run():
    """完整 e2e：跑一次 agent 后，TraceTree 应该渲染出 span 树。

    回归保护：之前 _render_trace_from_dict 内部调了 tree.clear_trace()，
    导致 self.clear() 破坏 widget 状态、再调 add_root 抛 AttributeError。
    """
    import json
    from pathlib import Path

    # 强制 mock provider 避免 .env 依赖
    state_path = Path.home() / ".tiny-claw" / "tui-state.json"
    state_path.parent.mkdir(parents=True, exist_ok=True)
    original = state_path.read_text(encoding="utf-8") if state_path.exists() else "{}"
    state_path.write_text(
        json.dumps({"provider": "mock", "workspace": "."}, ensure_ascii=False),
        encoding="utf-8",
    )
    try:
        from tiny_claw.tui import TUIApp

        app = TUIApp()
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            await pilot.pause()
            assert app._runner is not None, "engine init failed"

            app._handle_prompt("列出文件")
            for _ in range(80):
                await pilot.pause()
                if not app._busy:
                    break

            tree = app.query_one("TraceTree")
            assert tree.root is not None
            # root label 应该被改成 Agent.Run（不再是初始 "Trace"）
            label = str(tree.root.label)
            assert "Agent.Run" in label, f"expected Agent.Run, got {label!r}"
            # 至少有 Turn span 作为 children
            assert len(tree.root.children) >= 1
            turn_labels = [str(c.label) for c in tree.root.children]
            assert any("Turn-" in lbl for lbl in turn_labels), f"no Turn spans: {turn_labels}"
    finally:
        state_path.write_text(original, encoding="utf-8")


async def test_trace_reset_root_in_place():
    """_reset_root 应该原地修改 label，不调用 self.clear()。"""
    from textual.widgets import Tree
    from tiny_claw.tui.widgets.trace import TraceTree

    tree = TraceTree()
    # 在没有 mount 的情况下也能 reset
    tree._reset_root("New Root Label")
    assert str(tree.root.label) == "New Root Label"
    # 再次 reset
    tree._reset_root("Another Label")
    assert str(tree.root.label) == "Another Label"
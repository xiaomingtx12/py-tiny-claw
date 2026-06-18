"""TUI App 装配入口。

职责：
- 构造 Textual App
- 加载 SettingsStore
- 把 widgets 拼起来（主屏 + settings 屏）
- 提供 CLI 入口（from_args）

不做：具体 widgets 实现、agent 循环、事件订阅（在 widgets/* / reporter.py / runner.py）。
"""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import TYPE_CHECKING

from textual.app import App
from textual.binding import Binding

from .settings import SettingsStore

if TYPE_CHECKING:
    pass


class TUIApp(App):
    """tiny-claw 终端交互入口。"""

    TITLE = "tiny-claw"
    SUB_TITLE = "Agent Harness"

    CSS = """
    Screen {
        layout: vertical;
    }
    #placeholder {
        height: 100%;
        content-align: center middle;
        text-style: bold;
    }
    """

    BINDINGS = [
        Binding("ctrl+c", "quit", "Quit", show=True),
        Binding("tab", "toggle_settings", "Settings", show=True),
    ]

    def __init__(self, settings: SettingsStore | None = None) -> None:
        super().__init__()
        self._settings = settings or SettingsStore.load_or_default()

    @classmethod
    def from_args(cls, args: argparse.Namespace) -> "TUIApp":
        """从 CLI 参数构造 TUIApp。

        当前骨架阶段只读 workspace（来自 --dir），其它参数后续接入。
        """
        settings = SettingsStore.load_or_default()
        if getattr(args, "dir", None):
            settings.workspace = str(Path(args.dir).resolve())
        return cls(settings=settings)

    def compose(self) -> None:
        from textual.widgets import Static

        yield Static(
            f"tiny-claw TUI skeleton\n"
            f"workspace: {self._settings.workspace}\n"
            f"按 Tab 打开 Settings，按 Ctrl+C 退出",
            id="placeholder",
        )

    def action_toggle_settings(self) -> None:
        """打开/关闭 Settings 屏（骨架阶段先打日志）。"""
        self.log("Settings toggled (placeholder)")
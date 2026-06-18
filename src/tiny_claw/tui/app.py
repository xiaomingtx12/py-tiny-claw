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

from textual.app import App
from textual.binding import Binding
from textual.containers import Horizontal
from textual.widgets import Header

from .settings import SettingsStore
from .widgets.chat import ChatLog
from .widgets.input import PromptInput
from .widgets.status import StatusBar
from .widgets.trace import TraceTree


class TUIApp(App):
    """tiny-claw 终端交互入口。"""

    TITLE = "tiny-claw"
    SUB_TITLE = "Agent Harness"

    CSS = """
    Screen {
        layout: vertical;
    }
    #main-row {
        height: 1fr;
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
        settings = SettingsStore.load_or_default()
        if getattr(args, "dir", None):
            settings.workspace = str(Path(args.dir).resolve())
        return cls(settings=settings)

    def compose(self) -> None:
        yield Header(show_clock=False)
        with Horizontal(id="main-row"):
            yield ChatLog(id="chat-log")
            yield TraceTree()
        yield PromptInput(on_submit=self._handle_prompt)
        yield StatusBar(id="status-bar")

    def on_mount(self) -> None:
        chat = self.query_one(ChatLog)
        chat.write_assistant("tiny-claw TUI 已就绪。输入任务描述后按 Enter 发送。")
        status = self.query_one(StatusBar)
        status.update_idle(provider=self._settings.provider)

    def _handle_prompt(self, value: str) -> None:
        """用户按 Enter：当前骨架阶段仅 echo 到 chat，不启动 agent。"""
        chat = self.query_one(ChatLog)
        chat.write_user(value)
        chat.write_assistant("(骨架阶段：尚未接入 agent loop，将在后续 commit 接入)")

    def action_toggle_settings(self) -> None:
        from .screens.settings import SettingsScreen

        self.push_screen(SettingsScreen())
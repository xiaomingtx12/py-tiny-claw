"""Settings Screen：设置弹层。

骨架阶段：弹出一个空白 ModalScreen，并提供一个 close 行为。
后续 task 会扩展成实际可编辑的表单。

职责：弹层容器，不做具体控件布局（控件在 __init__ 里 compose）。
不做：状态持久化（settings.py 负责）、业务逻辑。
"""

from __future__ import annotations

from textual.containers import Container
from textual.screen import ModalScreen
from textual.widgets import Button, Static


class SettingsScreen(ModalScreen):
    """设置弹层（骨架版：仅展示标题与关闭按钮）。"""

    DEFAULT_CSS = """
    SettingsScreen {
        align: center middle;
    }
    SettingsScreen > Container {
        width: 60;
        height: auto;
        border: round $primary;
        padding: 1 2;
        background: $surface;
    }
    """

    def compose(self):
        with Container():
            yield Static("[bold]Settings[/bold]\n\n(待实现：workspace / provider / model / max_steps / stream)", id="settings-body")
            yield Button("Close", id="settings-close")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "settings-close":
            self.dismiss(None)
"""QuickSwitchScreen：单字段快速切换弹层（p / m 快捷键触发）。

与 SettingsScreen 的区别：只改一个字段，立刻应用，立刻关闭。
不做：持久化校验（直接复用 SettingsStore 的字段类型）。
"""

from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import Container
from textual.screen import ModalScreen
from textual.widgets import Input, Static


class QuickSwitchScreen(ModalScreen[str | None]):
    """单字段 quick switch 弹层。

    用户回车后 result 为字符串；ESC / Cancel 为 None。
    """

    DEFAULT_CSS = """
    QuickSwitchScreen {
        align: center middle;
    }
    QuickSwitchScreen > Container {
        width: 50;
        height: auto;
        border: round $accent;
        padding: 1 2;
        background: $surface;
    }
    #qs-input {
        margin-top: 1;
    }
    """

    def __init__(self, title: str, current: str, placeholder: str = "") -> None:
        super().__init__()
        self._title = title
        self._current = current

    def compose(self) -> ComposeResult:
        with Container():
            yield Static(f"[bold]{self._title}[/bold]\n当前：{self._current or '(default)'}")
            yield Input(placeholder="新值（回车确认，Esc 取消）", id="qs-input")

    def on_mount(self) -> None:
        self.query_one("#qs-input", Input).focus()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "qs-input":
            value = event.value.strip()
            self.dismiss(value if value else None)

    def on_key(self, event) -> None:  # type: ignore[no-untyped-def]
        if event.key == "escape":
            self.dismiss(None)
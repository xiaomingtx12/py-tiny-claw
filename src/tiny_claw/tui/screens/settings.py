"""Settings Screen：可编辑设置弹层。

职责：渲染表单、把用户输入打包成 SettingsStore 提交给 App。
不做：持久化（SettingsStore / app 负责）、引擎重建（app 负责）。
"""

from __future__ import annotations

from typing import Callable

from textual.app import ComposeResult
from textual.containers import Container, Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Label, Select, Static, Switch

from ..settings import SettingsStore


class SettingsScreen(ModalScreen[SettingsStore | None]):
    """设置弹层。

    用户修改字段后按 Apply → 把新的 SettingsStore 作为 result 传给调用方。
    按 Cancel / 关闭 → result 为 None。
    """

    DEFAULT_CSS = """
    SettingsScreen {
        align: center middle;
    }
    #settings-panel {
        width: 60;
        height: 33;
        border: round $primary;
        padding: 1 2;
        background: $surface;
    }
    #settings-title {
        height: 1;
    }
    #settings-form {
        height: 1fr;
    }
    .field-row {
        height: auto;
        margin-bottom: 1;
    }
    .field-label {
        width: 14;
        padding-top: 1;
    }
    .field-input {
        width: 1fr;
    }
    #settings-actions {
        height: 3;
        align-horizontal: right;
        align-vertical: bottom;
        margin-top: 1;
        background: $surface;
    }
    #settings-buttons {
        height: 3;
        align-horizontal: right;
        align-vertical: bottom;
        width: auto;
    }
    #settings-buttons Button {
        height: 3;
        min-width: 12;
    }
    Button {
        margin-left: 1;
    }
    """

    def __init__(self, current: SettingsStore) -> None:
        super().__init__()
        self._current = current

    def compose(self) -> ComposeResult:
        with Container(id="settings-panel"):
            yield Static("[bold]Settings[/bold]", id="settings-title")
            with VerticalScroll(id="settings-form"):
                with Container(classes="field-row"):
                    yield Label("Workspace", classes="field-label")
                    yield Input(
                        value=self._current.workspace,
                        placeholder="path to workspace dir",
                        id="f-workspace",
                        classes="field-input",
                    )
                with Container(classes="field-row"):
                    yield Label("Provider", classes="field-label")
                    yield Select(
                        options=[
                            ("mock", "mock"),
                            ("anthropic", "anthropic"),
                            ("openai-compatible", "openai-compatible"),
                            ("qwen", "qwen"),
                            ("deepseek", "deepseek"),
                            ("minimax", "minimax"),
                        ],
                        value=self._current.provider,
                        id="f-provider",
                        classes="field-input",
                        allow_blank=False,
                    )
                with Container(classes="field-row"):
                    yield Label("Model", classes="field-label")
                    yield Input(
                        value=self._current.model,
                        placeholder="(use provider default)",
                        id="f-model",
                        classes="field-input",
                    )
                with Container(classes="field-row"):
                    yield Label("Max Steps", classes="field-label")
                    yield Input(
                        value=str(self._current.max_steps),
                        id="f-max-steps",
                        classes="field-input",
                    )
                with Container(classes="field-row"):
                    yield Label("Stream", classes="field-label")
                    yield Switch(value=self._current.stream, id="f-stream")
            with Vertical(id="settings-actions"):
                with Horizontal(id="settings-buttons"):
                    yield Button("Apply", id="btn-apply", variant="primary")
                    yield Button("Cancel", id="btn-cancel")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "btn-cancel":
            self.dismiss(None)
            return
        if event.button.id == "btn-apply":
            new = self._collect()
            self.dismiss(new)
            return

    def _collect(self) -> SettingsStore:
        """从表单读取当前值，构造新的 SettingsStore。"""
        workspace = self.query_one("#f-workspace", Input).value.strip() or "."
        provider_raw = self.query_one("#f-provider", Select).value
        provider = provider_raw if isinstance(provider_raw, str) else self._current.provider
        model = self.query_one("#f-model", Input).value.strip()
        max_steps_raw = self.query_one("#f-max-steps", Input).value.strip()
        try:
            max_steps = int(max_steps_raw) if max_steps_raw else self._current.max_steps
        except ValueError:
            max_steps = self._current.max_steps
        stream = self.query_one("#f-stream", Switch).value
        return SettingsStore(
            workspace=workspace,
            provider=provider,
            model=model,
            max_steps=max_steps,
            stream=stream,
            last_prompts=list(self._current.last_prompts),
        )
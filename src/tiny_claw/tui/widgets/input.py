"""PromptInput widget：底部输入框。

职责：接收用户输入，回调 on_submit。
不做：发送逻辑、命令历史管理（历史在 app.py 里维护）。
"""

from __future__ import annotations

from typing import Callable

from textual.widgets import TextArea


class PromptInput(TextArea):
    """底部多行输入框：Enter 发送，Shift+Enter 换行。"""

    DEFAULT_CSS = """
    PromptInput {
        height: 3;
        border: round $accent;
    }
    """

    def __init__(self, on_submit: Callable[[str], None]) -> None:
        super().__init__(id="prompt-input")
        self._on_submit = on_submit
        # TextArea 默认 Enter 换行、Ctrl+J 也是换行；改成 Enter 发送
        self._submit_on_enter = True

    async def _on_key(self, event) -> None:  # type: ignore[no-untyped-def]
        if self._submit_on_enter and event.key == "enter":
            value = self.text.strip()
            if value:
                self.text = ""
                self._on_submit(value)
            event.prevent_default()
            event.stop()
            return
        await super()._on_key(event)
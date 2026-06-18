"""Status widget：底部状态栏。

职责：显示当前 step / cost / tokens + 键位提示。
不做：实时数据采集（数据由 app.py 灌进来）。
"""

from __future__ import annotations

from rich.text import Text
from textual.widgets import Static


class StatusBar(Static):
    """底部状态栏：常驻显示运行态摘要。"""

    DEFAULT_CSS = """
    StatusBar {
        height: 1;
        dock: bottom;
        background: $boost;
        color: $text;
        padding: 0 1;
    }
    """

    def update_status(
        self,
        step: int,
        cost_yuan: float,
        total_tokens: int,
        provider: str,
    ) -> None:
        text = Text()
        text.append(f"step {step} ", style="bold")
        text.append("│ ")
        text.append(f"cost ¥{cost_yuan:.4f} ", style="green")
        text.append("│ ")
        text.append(f"{total_tokens:,} tok ", style="cyan")
        text.append(f"│ {provider} ")
        text.append("│ ⏎ send ")
        text.append("│ Tab settings ")
        text.append("│ Ctrl+C quit", style="dim")
        self.update(text)

    def update_idle(self, provider: str) -> None:
        text = Text()
        text.append("idle ", style="dim")
        text.append("│ ")
        text.append(f"{provider} ", style="cyan")
        text.append("│ ⏎ send ")
        text.append("│ Tab settings ")
        text.append("│ Ctrl+C quit", style="dim")
        self.update(text)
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
        prompt_tokens: int,
        completion_tokens: int,
        provider: str,
    ) -> None:
        text = Text()
        text.append("● busy ", style="bold yellow")
        text.append("│ ")
        text.append(f"step {step} ", style="bold")
        text.append("│ ")
        text.append(f"¥{cost_yuan:.4f} ", style="green")
        text.append("│ ")
        text.append(f"{prompt_tokens:,}", style="cyan")
        text.append("/", style="dim")
        text.append(f"{completion_tokens:,} tok ", style="cyan")
        text.append(f"│ {provider} ", style="magenta")
        text.append("│ ⏎ send ", style="dim")
        text.append("│ Tab settings ", style="dim")
        self.update(text)

    def update_idle(self, provider: str) -> None:
        text = Text()
        text.append("○ idle ", style="dim green")
        text.append("│ ")
        text.append(provider, style="magenta")
        text.append(" │ ⏎ send ", style="dim")
        text.append("│ Tab settings ", style="dim")
        text.append("│ p Provider ", style="dim")
        text.append("│ m Model ", style="dim")
        text.append("│ Ctrl+L clear ", style="dim")
        text.append("│ Ctrl+C quit", style="dim")
        self.update(text)
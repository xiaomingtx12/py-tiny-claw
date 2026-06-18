"""InfoBar widget：Header 下方一行，显示当前 workspace / provider / model。

职责：渲染一行配置信息。
不做：实时数据采集（app.py 灌进来）、点击切换（用快捷键 p/m）。
"""

from __future__ import annotations

from rich.text import Text
from textual.widgets import Static


class InfoBar(Static):
    """顶部信息条：常驻显示当前配置（不在 dock 上方，header 下方）。"""

    DEFAULT_CSS = """
    InfoBar {
        height: 1;
        background: $boost-darken-1;
        color: $text;
        padding: 0 1;
    }
    """

    def update_info(self, workspace: str, provider: str, model: str) -> None:
        text = Text()
        text.append("📂 ", style="dim")
        text.append(_shorten(workspace, 32), style="cyan")
        text.append("  │  ", style="dim")
        text.append("🤖 ", style="dim")
        text.append(provider, style="bold green")
        text.append(" / ", style="dim")
        text.append(model, style="yellow")
        self.update(text)


def _shorten(path: str, max_len: int) -> str:
    """路径过长时显示 `.../尾段` 形式。"""
    if len(path) <= max_len:
        return path
    return "..." + path[-(max_len - 3):]
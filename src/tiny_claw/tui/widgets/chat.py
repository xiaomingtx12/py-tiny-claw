"""Chat widget：滚动消息流。

职责：接收已格式化的 Rich Text / 字符串，append 到日志区。
不做：用户输入、Agent 事件订阅、状态跟踪。

设计要点：
- 用 textual 的 RichLog（自带滚动）
- 五种角色配色在 app.py 里集中定义，本 widget 只负责接收
"""

from __future__ import annotations

import json

from rich.text import Text
from textual.widgets import RichLog

# 长输出的截断阈值（保留按 Enter 查看完整版的可能性，后续可扩展）
OUTPUT_TRUNCATE_LEN = 300


class ChatLog(RichLog):
    """对话流：左半屏主区域，滚动显示 user / assistant / tool 消息。"""

    DEFAULT_CSS = """
    ChatLog {
        height: 1fr;
        border: round $primary;
        padding: 0 1;
    }
    """

    def write_role(self, role: str, content: str) -> None:
        """按角色写入一条消息（带前缀和配色）。"""
        text = Text()
        text.append(f"[{role}] ", style="bold")
        text.append(content)
        self.write(text)

    def write_user(self, content: str) -> None:
        self.write_role("user", content)

    def write_thinking(self, step: int | None = None) -> None:
        suffix = f" (turn {step})" if step is not None else ""
        self.write(Text(f"[思考中...]{suffix} ", style="bold yellow"))

    def write_assistant(self, content: str) -> None:
        self.write_role("assistant", content)

    def write_tool_call(self, tool_name: str, arguments: dict) -> None:
        text = Text()
        text.append("[tool_call] ", style="bold cyan")
        text.append(tool_name, style="bold")
        if arguments:
            try:
                args_str = json.dumps(dict(arguments), ensure_ascii=False)
            except (TypeError, ValueError):
                args_str = str(arguments)
            text.append(f"({args_str})", style="cyan")
        else:
            text.append("()", style="dim")
        self.write(text)

    def write_tool_result(self, tool_name: str, output: str, is_error: bool) -> None:
        text = Text()
        marker = "[tool_result ✗]" if is_error else "[tool_result ✓]"
        style = "bold red" if is_error else "bold green"
        text.append(f"{marker} ", style=style)
        text.append(f"{tool_name}: ")
        if len(output) > OUTPUT_TRUNCATE_LEN:
            display = output[:OUTPUT_TRUNCATE_LEN] + f" ... [已截断，共 {len(output)} 字符]"
        else:
            display = output
        text.append(display, style="dim" if not is_error else "red")
        self.write(text)

    def clear_messages(self) -> None:
        self.clear()
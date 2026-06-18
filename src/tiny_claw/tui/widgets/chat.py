"""Chat widget：滚动消息流。

职责：接收已格式化的 Rich Text / 字符串，append 到日志区。
不做：用户输入、Agent 事件订阅、状态跟踪。

设计要点：
- 用 textual 的 RichLog（自带滚动）
- 五种角色配色在 app.py 里集中定义，本 widget 只负责接收
"""

from __future__ import annotations

from rich.text import Text
from textual.widgets import RichLog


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

    def write_thinking(self) -> None:
        self.write(Text("[思考中...] ", style="bold yellow"))

    def write_assistant(self, content: str) -> None:
        self.write_role("assistant", content)

    def write_tool_call(self, tool_name: str, arguments: dict) -> None:
        text = Text()
        text.append("[tool_call] ", style="bold cyan")
        text.append(f"{tool_name}({arguments})")
        self.write(text)

    def write_tool_result(self, tool_name: str, output: str, is_error: bool) -> None:
        text = Text()
        marker = "[tool_result ✗]" if is_error else "[tool_result ✓]"
        style = "bold red" if is_error else "bold green"
        text.append(f"{marker} ", style=style)
        text.append(f"{tool_name}: ")
        display = output if len(output) <= 200 else output[:200] + "... (已截断)"
        text.append(display, style="dim" if not is_error else "red")
        self.write(text)

    def clear_messages(self) -> None:
        self.clear()
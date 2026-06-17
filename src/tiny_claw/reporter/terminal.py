"""CLI Reporter：将引擎事件打印到 stdout。

审批相关的"双向人类通道"已经迁到
`tiny_claw.human_in_the_loop.human_channel.StdinHumanChannel`。
本 Reporter 保持纯"单向事件流"职责。
"""

from __future__ import annotations

from typing import Any

from .base import Reporter


class TerminalReporter(Reporter):
    """CLI 模式：将引擎事件打印到 stdout。"""

    def on_thinking(self) -> None:
        print("[思考中...]")

    def on_tool_call(self, tool_name: str, arguments: dict[str, Any]) -> None:
        print(f"[工具:{tool_name}] 调用，参数={arguments}")

    def on_tool_result(self, tool_name: str, output: str, is_error: bool) -> None:
        status = "失败" if is_error else "成功"
        display = output if len(output) <= 200 else output[:200] + "... (已截断)"
        print(f"[工具:{tool_name}] {status}，结果: {display}")

    def on_message(self, content: str) -> None:
        print(f"[助手] {content}")

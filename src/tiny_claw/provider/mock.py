from __future__ import annotations

from collections.abc import Sequence
from uuid import uuid4

from tiny_claw.schema import Message, Role, ToolCall, ToolDefinition

from .base import LLMProvider


def _extract_read_path(content: str) -> str:
    lowered = content.lower()
    for keyword in ("读取", "read", "读"):
        index = lowered.find(keyword)
        if index >= 0:
            return content[index + len(keyword) :].strip() or "README.md"
    return "README.md"


class MockProvider(LLMProvider):
    def generate(
        self,
        messages: Sequence[Message],
        available_tools: Sequence[ToolDefinition],
    ) -> Message:
        last = messages[-1]
        available_names = {tool.name for tool in available_tools}

        if last.role == Role.TOOL:
            return Message(role=Role.ASSISTANT, content=f"已收到观察结果，最终回答：\n{last.content}")

        lowered = last.content.lower()
        if last.role == Role.USER and any(word in lowered for word in ("read", "读取", "读")) and "read_file" in available_names:
            path = _extract_read_path(last.content)
            return Message(
                role=Role.ASSISTANT,
                content="我需要读取文件，因此调用 read_file 工具。",
                tool_calls=[
                    ToolCall(id=f"call_{uuid4().hex[:8]}", name="read_file", arguments={"path": path})
                ],
            )

        if last.role == Role.USER and "list_dir" in available_names:
            return Message(
                role=Role.ASSISTANT,
                content="我需要查看工作区，因此调用 list_dir 工具。",
                tool_calls=[
                    ToolCall(id=f"call_{uuid4().hex[:8]}", name="list_dir", arguments={"path": "."})
                ],
            )

        return Message(role=Role.ASSISTANT, content="MockProvider 已就绪，无需调用工具。")

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class Role(StrEnum):
    SYSTEM = "system"
    USER = "user"
    ASSISTANT = "assistant"
    TOOL = "tool"


@dataclass(slots=True)
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass(slots=True)
class ToolResult:
    tool_call_id: str
    output: str
    is_error: bool = False


@dataclass(slots=True)
class Usage:
    """记录单次大模型 API 调用的 Token 消耗。"""
    prompt_tokens: int = 0
    completion_tokens: int = 0


@dataclass(slots=True)
class ToolDefinition:
    name: str
    description: str
    input_schema: dict[str, Any]


@dataclass(slots=True)
class Message:
    role: Role
    content: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    tool_call_id: str | None = None
    # planned_tool_calls：Thinking 阶段模型"打算调什么工具"的结构化表达。
    # 从 DSML 字符串或文本规划中提取出来，让 Action 阶段能拿到规划信号，
    # 而不必直接吃 thinking.content（避免污染）。
    # 默认 None 表示没有规划（普通 Assistant 消息）。
    planned_tool_calls: list[ToolCall] | None = None
    # usage：单次 LLM API 调用的 Token 消耗。Provider 在解析响应时填充。
    usage: Usage | None = None

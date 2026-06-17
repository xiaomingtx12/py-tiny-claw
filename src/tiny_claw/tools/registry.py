from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from typing import Any

from tiny_claw.schema import ToolCall, ToolDefinition, ToolResult

logger = logging.getLogger(__name__)


class BaseTool(ABC):
    @property
    @abstractmethod
    def name(self) -> str:
        raise NotImplementedError

    @abstractmethod
    def definition(self) -> ToolDefinition:
        raise NotImplementedError

    @abstractmethod
    def execute(self, arguments: dict[str, Any]) -> str:
        raise NotImplementedError


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, BaseTool] = {}

    def register(self, tool: BaseTool) -> None:
        if tool.name in self._tools:
            logger.warning("工具 %r 已经被注册，将被覆盖。", tool.name)
        self._tools[tool.name] = tool
        logger.info("成功挂载工具: %s", tool.name)

    def get_available_tools(self) -> list[ToolDefinition]:
        return [tool.definition() for tool in self._tools.values()]

    def execute(self, call: ToolCall) -> ToolResult:
        tool = self._tools.get(call.name)
        if tool is None:
            return ToolResult(
                tool_call_id=call.id,
                output=f"错误：工具 '{call.name}' 尚未注册。",
                is_error=True,
            )

        try:
            output = tool.execute(call.arguments)
        except Exception as exc:
            # 把异常类型 + 原始消息都带上，让上游 RecoveryManager 能根据关键字分类
            # （例如 FileNotFoundError 会带 "No such file or directory"）
            return ToolResult(
                tool_call_id=call.id,
                output=f"执行 {call.name} 时出错：[{type(exc).__name__}] {exc}",
                is_error=True,
            )

        return ToolResult(tool_call_id=call.id, output=output)

"""工具注册表 + 执行路由。

设计：
- Registry 只关心"工具路由 + 执行"
- 审批 / Middleware 判定全部委托给 human_in_the_loop 包
  （通过 set_middleware_chain 注入，registry 不知道审批/权限的存在）
"""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from typing import Any, TYPE_CHECKING

from tiny_claw.schema import ToolCall, ToolDefinition, ToolResult

if TYPE_CHECKING:
    from tiny_claw.human_in_the_loop import MiddlewareChain
    from tiny_claw.observability.trace import Span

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
        # Middleware 链由 human_in_the_loop 包提供，set 时注入
        self._middleware_chain: "MiddlewareChain | None" = None

    def register(self, tool: BaseTool) -> None:
        if tool.name in self._tools:
            logger.warning("工具 %r 已经被注册，将被覆盖。", tool.name)
        self._tools[tool.name] = tool
        logger.info("成功挂载工具: %s", tool.name)

    def set_middleware_chain(self, chain: "MiddlewareChain") -> None:
        """注入 Middleware 链（从 human_in_the_loop 包提供）。"""
        self._middleware_chain = chain

    def get_available_tools(self) -> list[ToolDefinition]:
        return [tool.definition() for tool in self._tools.values()]

    def execute(self, call: ToolCall, parent_span: "Span | None" = None) -> ToolResult:
        """执行工具调用。parent_span 用于 ThreadPoolExecutor 场景下显式传递父 Span。"""
        from tiny_claw.observability.trace import end_span, start_span

        # 【埋点】工具执行 Span（parent_span 确保跨线程的父子关系正确）
        tool_span = start_span("Tool.Execute", parent_span=parent_span)
        tool_span.add_attr("tool_name", call.name)
        tool_span.add_attr("arguments", str(call.arguments))

        try:
            # 1. 路由查找
            tool = self._tools.get(call.name)
            if tool is None:
                tool_span.add_attr("error", f"工具 '{call.name}' 尚未注册")
                return ToolResult(
                    tool_call_id=call.id,
                    output=f"错误：工具 '{call.name}' 尚未注册。",
                    is_error=True,
                )

            # 2. 走 Middleware 链（如果注入了的话）
            if self._middleware_chain is not None:
                from tiny_claw.human_in_the_loop import GlobalApprovalMgr
                from tiny_claw.schema import DENY

                decision = self._middleware_chain.evaluate(call, GlobalApprovalMgr)
                if decision.action == DENY:
                    tool_span.add_attr("intercepted", True)
                    tool_span.add_attr("reject_reason", decision.reason)
                    return ToolResult(
                        tool_call_id=call.id,
                        output=f"执行被系统拦截：{decision.reason}",
                        is_error=True,
                    )
                # ALLOW / ASK 已通过人类批准 → 继续

            # 3. 执行底层工具
            try:
                output = tool.execute(call.arguments)
            except Exception as exc:
                tool_span.add_attr("error", str(exc))
                return ToolResult(
                    tool_call_id=call.id,
                    output=f"执行 {call.name} 时出错：[{type(exc).__name__}] {exc}",
                    is_error=True,
                )

            result = ToolResult(tool_call_id=call.id, output=output)
            tool_span.add_attr("output_preview", _truncate(output, 100))
            return result
        finally:
            end_span(tool_span)


def _truncate(s: str, max_len: int) -> str:
    if len(s) > max_len:
        return s[:max_len] + "..."
    return s

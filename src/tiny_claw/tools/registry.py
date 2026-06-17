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

    def execute(self, call: ToolCall) -> ToolResult:
        # 1. 路由查找
        tool = self._tools.get(call.name)
        if tool is None:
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
            return ToolResult(
                tool_call_id=call.id,
                output=f"执行 {call.name} 时出错：[{type(exc).__name__}] {exc}",
                is_error=True,
            )

        return ToolResult(tool_call_id=call.id, output=output)

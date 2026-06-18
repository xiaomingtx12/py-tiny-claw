"""Subagent 工具：让主 Agent 能拉起一个物理隔离的子智能体去执行探索任务。

参考 ref_docs/17｜任务委派：引入Subagent隔离复杂探索任务的上下文瓶颈.md。

设计：
- AgentRunner 是打破循环依赖的抽象协议：tools 包不能直接依赖 engine 包
- SubagentTool 持有 AgentRunner 引用 + 一个受限的只读 ToolRegistry
- 子 Agent 只有只读工具（read_file, list_dir, bash 的只读命令），不能修改文件
- 子 Agent 最多跑 10 个 turn，超时强制召回
- 子 Agent 停止调用工具时（纯文本回复），视为探索完成，返回总结
"""

from __future__ import annotations

import logging
from typing import Any, Protocol, TYPE_CHECKING

from tiny_claw.schema import ToolCall, ToolDefinition, ToolResult
from tiny_claw.tools.registry import BaseTool, ToolRegistry

if TYPE_CHECKING:
    from tiny_claw.observability.trace import Span

logger = logging.getLogger(__name__)


class AgentRunner(Protocol):
    """打破循环依赖的抽象接口：让 SubagentTool 能安全地拉起 Engine。

    Protocol 类不需要显式继承——任何实现了 run_sub() 的对象都满足此协议。
    """

    def run_sub(
        self,
        task_prompt: str,
        read_only_registry: ToolRegistrySubset,
    ) -> str:
        """启动一个匿名的、一次性的子智能体任务，返回其最终梳理出的纯文本总结。"""
        ...


class ToolRegistrySubset:
    """受限的工具注册表视图：只暴露 get_available_tools + execute，不暴露 register。

    SubagentTool 把只读工具的注册表包装成此对象传给 Engine.run_sub()，
    确保子 Agent 无法注册新工具，也无法修改现有工具。
    """

    def __init__(self, registry: ToolRegistry) -> None:
        self._registry = registry

    def get_available_tools(self) -> list[ToolDefinition]:
        return self._registry.get_available_tools()

    def execute(self, call: ToolCall, parent_span: "Span | None" = None) -> ToolResult:
        return self._registry.execute(call, parent_span=parent_span)


class SubagentTool(BaseTool):
    """派出一个专门用于深度探索（Exploration）的子智能体。

    当主 Agent 需要阅读大量代码、跨文件查找逻辑时调用此工具。
    子 Agent 在探索完毕后，返回一份极度精炼的摘要报告。
    """

    def __init__(
        self,
        runner: AgentRunner,
        read_only_registry: ToolRegistry,
    ) -> None:
        self._runner = runner
        self._read_only = ToolRegistrySubset(read_only_registry)

    @property
    def name(self) -> str:
        return "spawn_subagent"

    def definition(self) -> ToolDefinition:
        return ToolDefinition(
            name=self.name,
            description=(
                "派出一个专门用于深度探索（Exploration）的子智能体。"
                "当你需要阅读大量代码、跨文件查找逻辑时请调用此工具。"
                "它在探索完毕后，会给你返回一份极度精炼的摘要报告。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "task_prompt": {
                        "type": "string",
                        "description": "给子智能体下达的明确指令。",
                    },
                },
                "required": ["task_prompt"],
            },
        )

    def execute(self, arguments: dict[str, Any]) -> str:
        task_prompt = arguments.get("task_prompt", "")
        if not task_prompt:
            return "错误：缺少 task_prompt 参数。"

        logger.info("[Subagent] 主 Agent 发起委派！正在拉起探路者: [%s]...", task_prompt)

        try:
            summary = self._runner.run_sub(task_prompt, self._read_only)
        except Exception as exc:
            logger.error("[Subagent] 子智能体执行失败: %s", exc)
            return f"子智能体执行失败: {type(exc).__name__}: {exc}"

        logger.info("[Subagent] 子智能体任务结束。报告返回给主干...")
        return f"【子智能体探索报告】:\n{summary}"

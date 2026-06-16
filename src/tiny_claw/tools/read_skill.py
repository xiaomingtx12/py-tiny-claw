from __future__ import annotations

from typing import Any

from tiny_claw.context.skill import SkillLoader
from tiny_claw.schema import ToolDefinition

from .registry import BaseTool


class ReadSkillTool(BaseTool):
    def __init__(self, skill_loader: SkillLoader) -> None:
        self.skill_loader = skill_loader

    @property
    def name(self) -> str:
        return "read_skill"

    def definition(self) -> ToolDefinition:
        return ToolDefinition(
            name=self.name,
            description="加载指定技能的完整执行指南。当任务匹配某个可用技能的触发条件时调用此工具获取详细 SOP。",
            input_schema={
                "type": "object",
                "properties": {
                    "name": {
                        "type": "string",
                        "description": "技能名称，例如 git-workflow",
                    }
                },
                "required": ["name"],
            },
        )

    def execute(self, arguments: dict[str, Any]) -> str:
        name = arguments.get("name")
        if not isinstance(name, str) or not name.strip():
            return "错误：请提供技能名称。"

        body = self.skill_loader.load_skill_body(name.strip())
        if body is None:
            available = self.skill_loader.list_skill_names()
            if available:
                return f"未找到技能 '{name}'。可用技能: {', '.join(available)}"
            return f"未找到技能 '{name}'，当前没有任何可用技能。"

        return body

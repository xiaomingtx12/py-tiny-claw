from __future__ import annotations

from pathlib import Path
from typing import Any

from tiny_claw.schema import ToolDefinition

from .registry import BaseTool


class WriteFileTool(BaseTool):
    def __init__(self, work_dir: Path) -> None:
        self.work_dir = work_dir.resolve()

    @property
    def name(self) -> str:
        return "write_file"

    def definition(self) -> ToolDefinition:
        return ToolDefinition(
            name=self.name,
            description="创建或覆盖写入一个文件。如果目录不存在会自动创建。请提供相对于工作区的相对路径。",
            input_schema={
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "要写入的文件路径，如 src/main.py",
                    },
                    "content": {
                        "type": "string",
                        "description": "要写入的完整文件内容",
                    },
                },
                "required": ["path", "content"],
            },
        )

    def execute(self, arguments: dict[str, Any]) -> str:
        raw_path = arguments.get("path")
        if not isinstance(raw_path, str) or not raw_path.strip():
            raise ValueError("path 必须是非空字符串")

        content = arguments.get("content", "")
        if not isinstance(content, str):
            raise ValueError("content 必须是字符串")

        target = (self.work_dir / raw_path).resolve()
        if target != self.work_dir and self.work_dir not in target.parents:
            raise PermissionError("路径超出了工作区范围")

        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        return f"成功将内容写入到文件: {raw_path}"

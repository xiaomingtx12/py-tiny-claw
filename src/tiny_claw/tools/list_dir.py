from __future__ import annotations

from pathlib import Path
from typing import Any

from tiny_claw.schema import ToolDefinition

from .registry import BaseTool


class ListDirTool(BaseTool):
    def __init__(self, work_dir: Path) -> None:
        self.work_dir = work_dir.resolve()

    @property
    def name(self) -> str:
        return "list_dir"

    def definition(self) -> ToolDefinition:
        return ToolDefinition(
            name=self.name,
            description="列出工作区内的文件和目录。",
            input_schema={
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "相对工作区的目录路径，默认是 .",
                    }
                },
            },
        )

    def execute(self, arguments: dict[str, Any]) -> str:
        raw_path = arguments.get("path", ".")
        if not isinstance(raw_path, str) or not raw_path.strip():
            raise ValueError("path 必须是非空字符串")

        target = (self.work_dir / raw_path).resolve()
        if target != self.work_dir and self.work_dir not in target.parents:
            raise PermissionError("路径超出了工作区范围")
        if not target.is_dir():
            raise NotADirectoryError(raw_path)

        entries = []
        for child in sorted(target.iterdir(), key=lambda item: (not item.is_dir(), item.name.lower())):
            suffix = "/" if child.is_dir() else ""
            entries.append(f"{child.name}{suffix}")
        return "\n".join(entries) if entries else "<空目录>"

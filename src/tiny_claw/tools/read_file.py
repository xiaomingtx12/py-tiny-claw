from __future__ import annotations

from pathlib import Path
from typing import Any

from tiny_claw.schema import ToolDefinition

from .registry import BaseTool


class ReadFileTool(BaseTool):
    def __init__(self, work_dir: Path, max_chars: int = 8_000) -> None:
        self.work_dir = work_dir.resolve()
        self.max_chars = max_chars

    @property
    def name(self) -> str:
        return "read_file"

    def definition(self) -> ToolDefinition:
        return ToolDefinition(
            name=self.name,
            description="读取工作区内的文本文件，请使用相对路径。",
            input_schema={
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "相对工作区的文件路径，例如 README.md",
                    }
                },
                "required": ["path"],
            },
        )

    def execute(self, arguments: dict[str, Any]) -> str:
        raw_path = arguments.get("path")
        if not isinstance(raw_path, str) or not raw_path.strip():
            raise ValueError("path 必须是非空字符串")

        target = (self.work_dir / raw_path).resolve()
        if target != self.work_dir and self.work_dir not in target.parents:
            raise PermissionError(f"Permission denied: 路径 '{raw_path}' 超出了工作区范围")
        if not target.is_file():
            # 显式带上 POSIX 标准错误短语，便于上游 RecoveryManager 关键字匹配
            raise FileNotFoundError(f"No such file or directory: '{raw_path}'")

        content = target.read_text(encoding="utf-8")
        if len(content) > self.max_chars:
            return content[: self.max_chars] + f"\n\n...[由于内容过长，已被系统截断至前 {self.max_chars} 个字符]..."
        return content

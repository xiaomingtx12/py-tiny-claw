from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

from tiny_claw.schema import ToolDefinition

from .registry import BaseTool


class BashTool(BaseTool):
    def __init__(self, work_dir: Path, timeout: int = 30, max_chars: int = 8_000) -> None:
        self.work_dir = work_dir.resolve()
        self.timeout = timeout
        self.max_chars = max_chars

    @property
    def name(self) -> str:
        return "bash"

    def definition(self) -> ToolDefinition:
        return ToolDefinition(
            name=self.name,
            description=(
                "在当前工作区执行任意的 shell 命令。支持管道、重定向和链式命令（如 &&）。"
                "返回标准输出（stdout）和标准错误（stderr）。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "command": {
                        "type": "string",
                        "description": "要执行的 shell 命令，例如: ls -la 或 pytest",
                    }
                },
                "required": ["command"],
            },
        )

    def execute(self, arguments: dict[str, Any]) -> str:
        command = arguments.get("command")
        if not isinstance(command, str) or not command.strip():
            raise ValueError("command 必须是非空字符串")

        # 防线 1：工作区约束
        # 防线 2：超时控制
        try:
            result = subprocess.run(
                command,
                shell=True,
                capture_output=True,
                text=True,
                cwd=str(self.work_dir),
                timeout=self.timeout,
            )
        except subprocess.TimeoutExpired:
            return f"[警告: 命令执行超时({self.timeout}s)，已被系统强制终止。如果是启动常驻服务，请尝试将其转入后台。]"

        stdout = result.stdout
        stderr = result.stderr
        output_parts: list[str] = []
        if stdout:
            output_parts.append(stdout.rstrip("\n"))
        if stderr:
            output_parts.append(stderr.rstrip("\n"))

        output_str = "\n".join(output_parts)

        # 防线 3：错误原样回传（自纠错机制）
        if result.returncode != 0:
            prefix = f"执行报错 (exit code {result.returncode})"
            if output_str:
                return f"{prefix}:\n{output_str}"
            return f"{prefix}，无输出。"

        if not output_str:
            return "命令执行成功，无终端输出。"

        # 防线 4：长度截断保护
        if len(output_str) > self.max_chars:
            return (
                output_str[: self.max_chars]
                + f"\n\n...[终端输出过长，已截断至前 {self.max_chars} 个字符]..."
            )

        return output_str

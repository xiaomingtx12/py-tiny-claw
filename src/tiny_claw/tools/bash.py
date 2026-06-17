"""Bash 工具：跨平台执行 shell 命令。

设计目标：
- 在 Windows 上自动检测可用的 Unix shell（Git Bash / MSYS2 / WSL），切换 subprocess
  的 executable，让 `ls` / `cat` / `grep` 等命令开箱即用。
- 在所有平台上捕获常见失败模式（命令找不到、超时），给模型清晰的错误提示，
  让它能自纠错或切换到平台原生命令。
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from functools import lru_cache
from pathlib import Path
from typing import Any

from tiny_claw.schema import ToolDefinition

from .registry import BaseTool


@lru_cache(maxsize=1)
def _detect_unix_shell() -> str | None:
    """在 Windows 上探测一个可用的 Unix-like shell 可执行文件路径。

    返回值是绝对路径（用于 subprocess.run 的 executable 参数），找不到时返回 None。
    探测顺序：环境变量 BASH > PATH 中的 bash > Git Bash 默认安装位置。
    非 Windows 平台直接返回 None（系统自带的 /bin/sh 即可）。
    """
    if sys.platform != "win32":
        return None

    # 1. 显式覆盖：用户通过 BASH 环境变量指定
    env_bash = os.environ.get("BASH")
    if env_bash and Path(env_bash).is_file():
        return env_bash

    # 2. PATH 中的 bash / sh
    for name in ("bash", "sh"):
        found = shutil.which(name)
        if found:
            return found

    # 3. Git for Windows 的常见安装位置
    candidates = [
        r"D:\Git\usr\bin\bash.exe",
        r"C:\Program Files\Git\usr\bin\bash.exe",
        r"C:\Program Files (x86)\Git\usr\bin\bash.exe",
        r"D:\Program Files\Git\usr\bin\bash.exe",
    ]
    for c in candidates:
        if Path(c).is_file():
            return c

    return None


def _platform_hint() -> str:
    """返回给 tool description 的平台提示，让模型主动适配命令。"""
    if sys.platform == "win32":
        if _detect_unix_shell():
            return "当前运行在 Windows 上，工具已自动使用 Git Bash 等 Unix shell，`ls`/`cat`/`grep` 等命令可用。"
        return (
            "当前运行在 Windows 上且未检测到 Unix shell（如 Git Bash）。"
            "建议优先使用 Windows 原生命令：`dir` 代替 `ls`，`type` 代替 `cat`，`findstr` 代替 `grep`。"
        )
    return f"当前运行在 {sys.platform} 上，标准的 Unix 工具均可用。"


class BashTool(BaseTool):
    def __init__(self, work_dir: Path, timeout: int = 30, max_chars: int = 8_000) -> None:
        self.work_dir = work_dir.resolve()
        self.timeout = timeout
        self.max_chars = max_chars
        # 一次性探测，避免每条命令都重做
        self._shell_executable = _detect_unix_shell()

    @property
    def name(self) -> str:
        return "bash"

    def definition(self) -> ToolDefinition:
        return ToolDefinition(
            name=self.name,
            description=(
                "在当前工作区执行任意的 shell 命令。支持管道、重定向和链式命令（如 &&）。"
                "返回标准输出（stdout）和标准错误（stderr）。"
                + _platform_hint()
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

        # 防线 1：工作区约束 + 跨平台 shell 切换
        # Windows 上如果探测到 Git Bash，绕过 cmd.exe 直接调 bash -c <command>。
        # 必须用 [bash, "-c", command] 的列表形式（不能用 shell=True + executable，
        # 否则 Python 会把命令拼成 cmd /c，bash 收不到 -c）。
        if self._shell_executable is not None:
            run_kwargs: dict[str, Any] = {
                "shell": False,
                "capture_output": True,
                "cwd": str(self.work_dir),
                "timeout": self.timeout,
                "encoding": "utf-8",
                "errors": "replace",
            }
            run_args: list[str] = [self._shell_executable, "-c", command]
        else:
            # 走系统默认 shell（Windows=cmd.exe，Unix=/bin/sh）
            run_kwargs = {
                "shell": True,
                "capture_output": True,
                "text": True,
                "cwd": str(self.work_dir),
                "timeout": self.timeout,
            }
            run_args = [command]

        # 防线 2：超时控制
        try:
            result = subprocess.run(run_args, **run_kwargs)
        except subprocess.TimeoutExpired:
            return (
                f"[警告: 命令执行超时({self.timeout}s)，已被系统强制终止。"
                f"如果是启动常驻服务，请尝试将其转入后台。]"
            )

        stdout = result.stdout or ""
        stderr = result.stderr or ""
        output_parts: list[str] = []
        if stdout:
            output_parts.append(stdout.rstrip("\n"))
        if stderr:
            output_parts.append(stderr.rstrip("\n"))

        output_str = "\n".join(output_parts)

        # 防线 3：错误原样回传（自纠错机制）。
        # 在 Windows + cmd.exe 上，命令找不到通常表现为 returncode=1 并在 stderr 输出
        # "'xxx' is not recognized as an internal or external command"。我们追加一行提示，
        # 帮助模型快速切到正确的命令。
        if result.returncode != 0:
            prefix = f"执行报错 (exit code {result.returncode})"
            not_recognized = (
                "is not recognized" in stderr or "is not recognized" in stdout
            )
            hint = ""
            if not_recognized and self._shell_executable is None:
                hint = (
                    "\n[提示: Windows cmd.exe 不识别该命令。"
                    "请使用 Windows 原生命令（dir/type/findstr），"
                    "或安装 Git Bash 让 Agent 走 Unix 工具集。]"
                )
            if output_str:
                return f"{prefix}:\n{output_str}{hint}"
            return f"{prefix}，无输出。{hint}".rstrip()

        if not output_str:
            return "命令执行成功，无终端输出。"

        # 防线 4：长度截断保护
        if len(output_str) > self.max_chars:
            return (
                output_str[: self.max_chars]
                + f"\n\n...[终端输出过长，已截断至前 {self.max_chars} 个字符]..."
            )

        return output_str

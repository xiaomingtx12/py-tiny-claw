from __future__ import annotations

from pathlib import Path

DEFAULT_SYSTEM_PROMPT = """你是 py-tiny-claw，一个极简的编程 Agent Harness。
你通过透明的 ReAct 循环解决任务，并且只能在配置的工作区内操作。
"""


def load_system_prompt(work_dir: Path) -> str:
    agents_file = work_dir / "AGENTS.md"
    if agents_file.is_file():
        return DEFAULT_SYSTEM_PROMPT + "\n" + agents_file.read_text(encoding="utf-8")
    return DEFAULT_SYSTEM_PROMPT

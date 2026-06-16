from __future__ import annotations

from pathlib import Path

DEFAULT_SYSTEM_PROMPT = """你是 py-tiny-claw，一个极简的编程 Agent Harness。
你通过透明的 ReAct 循环解决任务，并且只能在配置的工作区内操作。
"""


def load_system_prompt(work_dir: Path) -> str:
    claw_md = work_dir / "CLAW.md"
    if claw_md.is_file():
        return DEFAULT_SYSTEM_PROMPT + "\n" + claw_md.read_text(encoding="utf-8")
    return DEFAULT_SYSTEM_PROMPT

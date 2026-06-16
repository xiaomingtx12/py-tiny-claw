from __future__ import annotations

import argparse
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tiny_claw.context import load_system_prompt
from tiny_claw.engine import AgentEngine
from tiny_claw.provider import MockProvider
from tiny_claw.tools import ListDirTool, ReadFileTool, ToolRegistry


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="claw", description="运行 py-tiny-claw Agent Harness。")
    parser.add_argument("--prompt", default="列出文件", help="交给 Agent 执行的任务描述，默认：列出文件")
    parser.add_argument("--dir", default=".", help="Agent 工作区目录")
    parser.add_argument("--no-thinking", action="store_true", help="关闭每轮行动前的慢思考阶段")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    work_dir = Path(args.dir).resolve()

    registry = ToolRegistry()
    registry.register(ListDirTool(work_dir))
    registry.register(ReadFileTool(work_dir))

    engine = AgentEngine(
        provider=MockProvider(),
        registry=registry,
        system_prompt=load_system_prompt(work_dir),
        work_dir=work_dir,
        enable_thinking=not args.no_thinking,
    )
    engine.run(args.prompt)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())

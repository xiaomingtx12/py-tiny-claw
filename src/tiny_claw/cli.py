from __future__ import annotations

import argparse
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tiny_claw.config import load_env_file
from tiny_claw.context import load_system_prompt
from tiny_claw.engine import AgentEngine
from tiny_claw.provider import MockProvider, anthropic_config, openai_compatible_config, qwen_config
from tiny_claw.tools import BashTool, EditFileTool, ListDirTool, ReadFileTool, ToolRegistry, WriteFileTool


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="claw", description="运行 py-tiny-claw Agent Harness。")
    parser.add_argument("--prompt", default="列出文件", help="交给 Agent 执行的任务描述，默认：列出文件")
    parser.add_argument("--dir", default=".", help="Agent 工作区目录")
    parser.add_argument("--no-thinking", action="store_true", help="关闭每轮行动前的慢思考阶段")
    parser.add_argument(
        "--provider",
        choices=["mock", "anthropic", "openai-compatible", "qwen"],
        default="mock",
        help="选择模型 Provider，默认：mock",
    )
    parser.add_argument("--model", help="覆盖 Provider 默认模型")
    return parser


def load_project_env(work_dir: Path) -> None:
    for directory in (work_dir, *work_dir.parents):
        env_file = directory / ".env"
        pyproject = directory / "pyproject.toml"
        if env_file.is_file() or pyproject.is_file():
            load_env_file(env_file)
            return


def create_provider(provider_name: str, model: str | None):
    if provider_name == "mock":
        return MockProvider()
    if provider_name == "anthropic":
        from tiny_claw.provider.anthropic_provider import AnthropicProvider

        return AnthropicProvider(anthropic_config(model))
    if provider_name == "openai-compatible":
        from tiny_claw.provider.openai_compatible import OpenAICompatibleProvider

        return OpenAICompatibleProvider(openai_compatible_config(model))
    if provider_name == "qwen":
        from tiny_claw.provider.openai_compatible import OpenAICompatibleProvider

        return OpenAICompatibleProvider(qwen_config(model))
    raise ValueError(f"未知 Provider：{provider_name}")


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    work_dir = Path(args.dir).resolve()
    load_project_env(work_dir)

    registry = ToolRegistry()
    registry.register(ListDirTool(work_dir))
    registry.register(ReadFileTool(work_dir))
    registry.register(WriteFileTool(work_dir))
    registry.register(BashTool(work_dir))
    registry.register(EditFileTool(work_dir))

    engine = AgentEngine(
        provider=create_provider(args.provider, args.model),
        registry=registry,
        system_prompt=load_system_prompt(work_dir),
        work_dir=work_dir,
        enable_thinking=not args.no_thinking,
    )
    engine.run(args.prompt)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())

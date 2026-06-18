from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import TYPE_CHECKING

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tiny_claw.config import load_env_file
from tiny_claw.context import PromptComposer
from tiny_claw.engine import AgentEngine
from tiny_claw.provider import (
    MockProvider,
    anthropic_config,
    deepseek_config,
    minimax_config,
    openai_compatible_config,
    qwen_config,
)
from tiny_claw.tools import BashTool, EditFileTool, ListDirTool, ReadFileTool, ReadSkillTool, ToolRegistry, WriteFileTool

if TYPE_CHECKING:
    from tiny_claw.provider.base import LLMProvider


def _apply_permissions_config(work_dir: Path) -> None:
    """探测 work_dir/.claw/permissions.yaml，存在则加载到全局。"""
    from tiny_claw.human_in_the_loop import set_permissions_config

    set_permissions_config(work_dir)


def _build_middleware_chain(enable_approval: bool):
    """构造 Middleware 链；--no-approval 时返回空链。"""
    from tiny_claw.human_in_the_loop import build_default_chain

    return build_default_chain(include_dangerous_command=enable_approval)


def _setup_human_channel(args: argparse.Namespace) -> None:
    """根据 mode 装配 HumanChannel + 设置为 current。"""
    from tiny_claw.human_in_the_loop import (
        StdinHumanChannel,
        set_current_human_channel,
    )

    if args.mode == "cli":
        # CLI 用 StdinHumanChannel（后台线程从 stdin 读 approve/reject）
        set_current_human_channel(StdinHumanChannel())
    # 飞书模式由 FeishuBot 启动时自行设置 FeishuHumanChannel
    else:
        # 默认也用 StdinHumanChannel 兜底（飞书未配 App 时走 CLI 审批）
        set_current_human_channel(StdinHumanChannel())


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="claw", description="运行 py-tiny-claw Agent Harness。")
    parser.add_argument("--prompt", default="列出文件", help="交给 Agent 执行的任务描述，默认：列出文件")
    parser.add_argument("--dir", default=".", help="Agent 工作区目录")
    parser.add_argument("--no-thinking", action="store_true", help="关闭每轮行动前的慢思考阶段")
    parser.add_argument(
        "--plan-mode",
        action=argparse.BooleanOptionalAction,
        default=False,
        help="开启 Plan Mode：注入 PLAN.md / TODO.md 状态外部化规范（默认：关闭）",
    )
    parser.add_argument(
        "--provider",
        choices=["mock", "anthropic", "openai-compatible", "qwen", "minimax", "deepseek"],
        default="mock",
        help="选择模型 Provider，默认：mock",
    )
    parser.add_argument("--model", help="覆盖 Provider 默认模型")
    parser.add_argument(
        "--mode",
        choices=["cli", "feishu", "feishu-ws"],
        default="cli",
        help="运行模式：cli 终端交互 / feishu 飞书 Webhook / feishu-ws 飞书 WebSocket 长连接 (默认 cli)",
    )
    parser.add_argument("--port", type=int, default=48080, help="飞书模式 HTTP 端口 (默认 48080)")
    parser.add_argument(
        "--approval",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="开启危险命令拦截与人工审批（默认：开启）。关闭后 Middleware 不再挂起等待。",
    )
    parser.add_argument(
        "--tui",
        action="store_true",
        help="启动 TUI（Terminal UI）模式：连续对话、实时 Trace、即时切换配置。",
    )
    return parser


def load_project_env(work_dir: Path) -> None:
    for directory in (work_dir, *work_dir.parents):
        env_file = directory / ".env"
        pyproject = directory / "pyproject.toml"
        if env_file.is_file() or pyproject.is_file():
            load_env_file(env_file)
            return


def create_provider(provider_name: str, model: str | None) -> "LLMProvider":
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
    if provider_name == "minimax":
        from tiny_claw.provider.openai_compatible import OpenAICompatibleProvider

        return OpenAICompatibleProvider(minimax_config(model))
    if provider_name == "deepseek":
        from tiny_claw.provider.openai_compatible import OpenAICompatibleProvider

        return OpenAICompatibleProvider(deepseek_config(model))
    raise ValueError(f"未知 Provider：{provider_name}")


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    if args.tui:
        return _main_tui(args)

    if args.mode == "feishu":
        return _main_feishu(args)

    if args.mode == "feishu-ws":
        return _main_feishu_ws(args)

    return _main_cli(args)


def _main_tui(args: argparse.Namespace) -> int:
    """TUI 模式：启动 Textual 终端界面。"""
    from tiny_claw.tui import TUIApp

    work_dir = Path(args.dir).resolve()
    load_project_env(work_dir)
    _apply_permissions_config(work_dir)

    app = TUIApp.from_args(args)
    app.run()
    return 0


def _main_cli(args: argparse.Namespace) -> int:
    work_dir = Path(args.dir).resolve()
    load_project_env(work_dir)
    _apply_permissions_config(work_dir)
    _setup_human_channel(args)

    engine, registry, session = _build_engine(args, work_dir, "cli_session")
    engine.run(args.prompt, work_dir=work_dir)
    return 0


def _main_feishu(args: argparse.Namespace) -> int:
    """飞书机器人模式：启动 FastAPI HTTP 服务，监听飞书 Webhook 回调。"""
    from tiny_claw.reporter import get_feishu_bot

    FeishuBot = get_feishu_bot()

    work_dir = Path(args.dir).resolve()
    load_project_env(work_dir)
    _apply_permissions_config(work_dir)

    engine, registry, session = _build_engine(args, work_dir, "feishu_server")

    bot = FeishuBot(engine, work_dir)
    import uvicorn

    verify_token = os.getenv("FEISHU_VERIFY_TOKEN", "")
    encrypt_key = os.getenv("FEISHU_ENCRYPT_KEY", "") or None
    app = bot.create_app(verify_token, encrypt_key)
    uvicorn.run(app, host="0.0.0.0", port=args.port)

    return 0


def _main_feishu_ws(args: argparse.Namespace) -> int:
    """飞书 WebSocket 长连接模式：主动连接飞书服务器，无需公网 IP。"""
    import logging

    from tiny_claw.reporter import get_feishu_bot

    FeishuBot = get_feishu_bot()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(name)s] %(message)s",
        datefmt="%H:%M:%S",
    )

    work_dir = Path(args.dir).resolve()
    load_project_env(work_dir)
    _apply_permissions_config(work_dir)

    engine, registry, session = _build_engine(args, work_dir, "feishu_ws")

    bot = FeishuBot(engine, work_dir)
    verify_token = os.getenv("FEISHU_VERIFY_TOKEN", "")
    encrypt_key = os.getenv("FEISHU_ENCRYPT_KEY", "") or None
    ws_client = bot.create_ws_client(verify_token, encrypt_key)
    logger = logging.getLogger(__name__)
    logger.info("py-tiny-claw 飞书 WebSocket 长连接模式启动中...")
    ws_client.start()

    return 0


def _build_engine(
    args: argparse.Namespace,
    work_dir: Path,
    session_id: str,
) -> tuple[AgentEngine, ToolRegistry, "Session"]:
    """三种运行模式共享的引擎组装逻辑。返回 (engine, registry, session)。"""
    from tiny_claw.observability import CostTracker
    from tiny_claw.session import Session
    from tiny_claw.tools.subagent import SubagentTool

    session = Session(session_id=session_id, work_dir=work_dir)

    # 只读工具注册表（给 Subagent 用，内部实现细节，不打日志）
    import logging as _logging
    _registry_logger = _logging.getLogger("tiny_claw.tools.registry")
    _prev_level = _registry_logger.level
    _registry_logger.setLevel(_logging.WARNING)
    try:
        read_only_registry = ToolRegistry()
        read_only_registry.register(ListDirTool(work_dir))
        read_only_registry.register(ReadFileTool(work_dir))
        read_only_registry.register(BashTool(work_dir))
    finally:
        _registry_logger.setLevel(_prev_level)

    # 主工具注册表
    registry = ToolRegistry()
    registry.register(ListDirTool(work_dir))
    registry.register(ReadFileTool(work_dir))
    registry.register(WriteFileTool(work_dir))
    registry.register(BashTool(work_dir))
    registry.register(EditFileTool(work_dir))

    composer = PromptComposer(work_dir)
    registry.register(ReadSkillTool(composer.skill_loader))
    registry.set_middleware_chain(_build_middleware_chain(args.approval))

    real_provider = create_provider(args.provider, args.model)
    tracked_provider = CostTracker(real_provider, session=session)

    engine = AgentEngine(
        provider=tracked_provider,
        registry=registry,
        enable_thinking=not args.no_thinking,
        plan_mode=args.plan_mode,
    )

    # Subagent 需要 Engine 引用，所以先创建 Engine 再注册
    registry.register(SubagentTool(engine, read_only_registry))

    return engine, registry, session


if __name__ == "__main__":
    raise SystemExit(main())

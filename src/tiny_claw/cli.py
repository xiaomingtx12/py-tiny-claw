from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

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


# 默认挂载的 Middleware：黑名单拦截 + 灰名单人工审批
# 参考 docs/20-middleware-approval.md
def _default_approval_middleware(call):
    from tiny_claw.tools.approval import is_dangerous_command
    return is_dangerous_command(call.name, dict(call.arguments or {}))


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
    if provider_name == "minimax":
        from tiny_claw.provider.openai_compatible import OpenAICompatibleProvider

        return OpenAICompatibleProvider(minimax_config(model))
    if provider_name == "deepseek":
        from tiny_claw.provider.openai_compatible import OpenAICompatibleProvider

        return OpenAICompatibleProvider(deepseek_config(model))
    raise ValueError(f"未知 Provider：{provider_name}")


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    if args.mode == "feishu":
        return _main_feishu(args)

    if args.mode == "feishu-ws":
        return _main_feishu_ws(args)

    return _main_cli(args)


def _main_cli(args: argparse.Namespace) -> int:
    work_dir = Path(args.dir).resolve()
    load_project_env(work_dir)
    _apply_permissions_config(work_dir)
    _setup_human_channel(args)

    registry = ToolRegistry()
    registry.register(ListDirTool(work_dir))
    registry.register(ReadFileTool(work_dir))
    registry.register(WriteFileTool(work_dir))
    registry.register(BashTool(work_dir))
    registry.register(EditFileTool(work_dir))

    # ReadSkillTool 需要 SkillLoader，这里只为注册工具创建临时 Composer
    composer = PromptComposer(work_dir)
    registry.register(ReadSkillTool(composer.skill_loader))

    registry.set_middleware_chain(_build_middleware_chain(args.approval))

    engine = AgentEngine(
        provider=create_provider(args.provider, args.model),
        registry=registry,
        enable_thinking=not args.no_thinking,
        plan_mode=args.plan_mode,
    )
    # 使用向后兼容的 run() 接口
    engine.run(args.prompt, work_dir=work_dir)

    return 0


def _main_feishu(args: argparse.Namespace) -> int:
    """飞书机器人模式：启动 FastAPI HTTP 服务，监听飞书 Webhook 回调。"""
    from tiny_claw.reporter import get_feishu_bot

    FeishuBot = get_feishu_bot()

    work_dir = Path(args.dir).resolve()
    load_project_env(work_dir)
    _apply_permissions_config(work_dir)

    registry = ToolRegistry()
    registry.register(ListDirTool(work_dir))
    registry.register(ReadFileTool(work_dir))
    registry.register(WriteFileTool(work_dir))
    registry.register(BashTool(work_dir))
    registry.register(EditFileTool(work_dir))

    composer = PromptComposer(work_dir)
    registry.register(ReadSkillTool(composer.skill_loader))

    registry.set_middleware_chain(_build_middleware_chain(args.approval))

    engine = AgentEngine(
        provider=create_provider(args.provider, args.model),
        registry=registry,
        enable_thinking=not args.no_thinking,
        plan_mode=args.plan_mode,
    )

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

    registry = ToolRegistry()
    registry.register(ListDirTool(work_dir))
    registry.register(ReadFileTool(work_dir))
    registry.register(WriteFileTool(work_dir))
    registry.register(BashTool(work_dir))
    registry.register(EditFileTool(work_dir))

    composer = PromptComposer(work_dir)
    registry.register(ReadSkillTool(composer.skill_loader))

    registry.set_middleware_chain(_build_middleware_chain(args.approval))

    engine = AgentEngine(
        provider=create_provider(args.provider, args.model),
        registry=registry,
        enable_thinking=not args.no_thinking,
        plan_mode=args.plan_mode,
    )

    bot = FeishuBot(engine, work_dir)
    verify_token = os.getenv("FEISHU_VERIFY_TOKEN", "")
    encrypt_key = os.getenv("FEISHU_ENCRYPT_KEY", "") or None
    ws_client = bot.create_ws_client(verify_token, encrypt_key)
    logger = __import__("logging").getLogger(__name__)
    logger.info("🚀 py-tiny-claw 飞书 WebSocket 长连接模式启动中...")
    ws_client.start()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())

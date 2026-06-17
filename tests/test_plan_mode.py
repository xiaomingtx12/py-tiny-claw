"""Plan Mode 单元测试 + 与 AgentEngine 的集成测试。

参考 docs/17-plan-mode.md。
"""

from __future__ import annotations

import threading
from pathlib import Path

from tiny_claw.context import PromptComposer
from tiny_claw.engine import AgentEngine
from tiny_claw.provider import LLMProvider
from tiny_claw.reporter import Reporter
from tiny_claw.schema import Message, Role
from tiny_claw.session import Session
from tiny_claw.tools import ToolRegistry


# ============== PromptComposer 纯逻辑测试 ==============


def test_composer_plan_mode_off_no_plan_rules(tmp_path: Path) -> None:
    c = PromptComposer(tmp_path, plan_mode=False)
    msg = c.build()
    assert "Plan Mode: ON" not in msg.content
    assert "PLAN.md" not in msg.content
    assert "TODO.md" not in msg.content


def test_composer_plan_mode_on_injects_all_steps(tmp_path: Path) -> None:
    c = PromptComposer(tmp_path, plan_mode=True)
    msg = c.build()
    # 三段强制协议必须都出现
    assert "Plan Mode: ON" in msg.content
    assert "[STEP 1: 强制环境嗅探" in msg.content
    assert "[STEP 2: 严格的单步执行" in msg.content
    assert "[STEP 3: 迷失时的自救]" in msg.content
    # 关键文件标识
    assert "PLAN.md" in msg.content
    assert "TODO.md" in msg.content
    # Checkbox 格式提示
    assert "- [ ]" in msg.content
    assert "- [x]" in msg.content


def test_composer_plan_mode_preserves_core_and_claw(tmp_path: Path) -> None:
    # 极简内核：CLAW.md
    (tmp_path / "CLAW.md").write_text("# Project Rules\n- Use JSON API\n", encoding="utf-8")
    c = PromptComposer(tmp_path, plan_mode=True)
    content = c.build().content

    # 1. 极简内核仍然存在
    assert "py-tiny-claw" in content
    assert "核心纪律" in content
    # 2. Plan Mode 规则位于内核之后
    core_pos = content.find("核心纪律")
    plan_pos = content.find("Plan Mode: ON")
    claw_pos = content.find("Project Rules")
    assert core_pos < plan_pos < claw_pos


def test_composer_plan_mode_default_false(tmp_path: Path) -> None:
    # 不显式传 plan_mode：默认 False
    c = PromptComposer(tmp_path)
    assert c.plan_mode is False
    assert "Plan Mode: ON" not in c.build().content


# ============== 与 AgentEngine 的集成测试 ==============


class NoopProvider(LLMProvider):
    """直接返回"任务完成"，不调任何工具；用于验证 plan_mode 是否传到 composer。"""

    def __init__(self) -> None:
        self.captured_system: str = ""

    def generate(self, messages, available_tools):
        # 抓取 system 消息内容（仅第一次调用即可）
        for m in messages:
            if m.role == Role.SYSTEM and not self.captured_system:
                self.captured_system = m.content
                break
        return Message(role=Role.ASSISTANT, content="done")


class NoopReporter(Reporter):
    def on_thinking(self) -> None: ...
    def on_tool_call(self, tool_name: str, arguments: dict) -> None: ...
    def on_tool_result(self, tool_name: str, output: str, is_error: bool) -> None: ...
    def on_message(self, content: str) -> None: ...


def test_engine_default_plan_mode_off(tmp_path: Path) -> None:
    provider = NoopProvider()
    engine = AgentEngine(provider=provider, registry=ToolRegistry(), enable_thinking=False)
    session = Session(session_id="pm_off", work_dir=tmp_path)
    session.append(Message(role=Role.USER, content="hi"))
    engine.run_once(session, reporter=NoopReporter())
    assert "Plan Mode: ON" not in provider.captured_system


def test_engine_plan_mode_on_propagates_to_composer(tmp_path: Path) -> None:
    provider = NoopProvider()
    engine = AgentEngine(
        provider=provider,
        registry=ToolRegistry(),
        enable_thinking=False,
        plan_mode=True,
    )
    session = Session(session_id="pm_on", work_dir=tmp_path)
    session.append(Message(role=Role.USER, content="hi"))
    engine.run_once(session, reporter=NoopReporter())
    assert "Plan Mode: ON" in provider.captured_system
    assert "PLAN.md" in provider.captured_system
    assert "TODO.md" in provider.captured_system


# ============== CLI 参数解析测试 ==============


def test_cli_plan_mode_flag_off_by_default() -> None:
    from tiny_claw.cli import build_parser

    args = build_parser().parse_args(["--prompt", "x"])
    assert args.plan_mode is False


def test_cli_plan_mode_flag_on() -> None:
    from tiny_claw.cli import build_parser

    args = build_parser().parse_args(["--prompt", "x", "--plan-mode"])
    assert args.plan_mode is True


def test_cli_no_plan_mode_flag() -> None:
    from tiny_claw.cli import build_parser

    # --plan-mode 开启后再用 --no-plan-mode 显式关闭
    args = build_parser().parse_args(["--prompt", "x", "--plan-mode", "--no-plan-mode"])
    assert args.plan_mode is False

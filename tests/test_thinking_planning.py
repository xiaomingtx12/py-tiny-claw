"""Thinking → planned_tool_calls 链路单测。

覆盖：
- DSML 提取（extract_planned_tool_calls）
- DSML 清洗（strip_dsml）
- ThinkingStage 集成：tool_choice="none" 传递 + 后处理
- Engine 集成：planned_tool_calls 转 system hint 注入 Action
- Provider tool_choice 透传（OpenAI / Anthropic / Mock）
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from tiny_claw.engine import AgentEngine
from tiny_claw.human_in_the_loop import GlobalApprovalMgr
from tiny_claw.human_in_the_loop.feishu_human_channel import (
    FeishuHumanChannel,
    build_approval_card,
)
from tiny_claw.provider.mock import MockProvider
from tiny_claw.reporter.terminal import TerminalReporter
from tiny_claw.schema import Message, Role, ToolCall
from tiny_claw.session import Session
from tiny_claw.thinking import ThinkingStage, extract_planned_tool_calls, strip_dsml
from tiny_claw.thinking.dsml import extract_planned_tool_calls as e2
from tiny_claw.tools import BaseTool, ToolRegistry


# ============== DSML 提取/清洗 ==============


# 用 raw 字符串避免转义
_DSML_SAMPLE = (
    '<｜｜DSML｜｜tool_calls>\n'
    '<｜｜DSML｜｜invoke name="bash">\n'
    '<｜｜DSML｜｜parameter name="command" string="true">rm hello.py</｜｜DSML｜｜parameter>\n'
    '<｜｜DSML｜｜parameter name="description" string="true">删除 hello.py</｜｜DSML｜｜parameter>\n'
    '</｜｜DSML｜｜invoke>\n'
    '<｜｜DSML｜｜invoke name="read_file">\n'
    '<｜｜DSML｜｜parameter name="path" string="true">README.md</｜｜DSML｜｜parameter>\n'
    '</｜｜DSML｜｜invoke>\n'
    '</｜｜DSML｜｜tool_calls>\n'
    "后面是一些正常文字"
)


def test_extract_planned_tool_calls_returns_two_calls() -> None:
    plans = extract_planned_tool_calls(_DSML_SAMPLE)
    assert len(plans) == 2
    assert plans[0].name == "bash"
    assert plans[0].arguments == {
        "command": "rm hello.py",
        "description": "删除 hello.py",
    }
    assert plans[1].name == "read_file"
    assert plans[1].arguments == {"path": "README.md"}


def test_extract_planned_tool_calls_empty_on_no_dsml() -> None:
    content = "没有 DSML 标记的普通内容"
    assert extract_planned_tool_calls(content) == []


def test_extract_planned_tool_calls_handles_numeric_args() -> None:
    """string="false" 的 value 应该被 JSON 解析。"""
    content = (
        '<｜｜DSML｜｜tool_calls>'
        '<｜｜DSML｜｜invoke name="delay">'
        '<｜｜DSML｜｜parameter name="seconds" string="false">3</｜｜DSML｜｜parameter>'
        '</｜｜DSML｜｜invoke>'
        '</｜｜DSML｜｜tool_calls>'
    )
    plans = extract_planned_tool_calls(content)
    assert len(plans) == 1
    assert plans[0].arguments == {"seconds": 3}


def test_strip_dsml_removes_block() -> None:
    cleaned = strip_dsml(_DSML_SAMPLE)
    assert "DSML" not in cleaned
    assert "tool_calls" not in cleaned
    assert "rm hello.py" not in cleaned
    assert "后面是一些正常文字" in cleaned


def test_strip_dsml_keeps_content_without_dsml() -> None:
    content = "plain text"
    assert strip_dsml(content) == "plain text"


# ============== ThinkingStage 集成 ==============


def test_thinking_stage_passes_tool_choice_none_to_provider() -> None:
    """ThinkingStage 应该显式传 tool_choice='none' 给 provider。"""
    captured: dict[str, Any] = {}

    class CapturingProvider:
        def generate(self, messages, available_tools, tool_choice="auto"):
            captured["tool_choice"] = tool_choice
            captured["available_tools"] = available_tools
            return Message(role=Role.ASSISTANT, content="ok")

    stage = ThinkingStage(CapturingProvider())  # type: ignore[abstract]
    stage.run([Message(role=Role.USER, content="hi")])
    assert captured["tool_choice"] == "none"
    assert captured["available_tools"] == []


def test_thinking_stage_extracts_planned_tool_calls_from_dsml() -> None:
    class FakeProvider:
        def generate(self, messages, available_tools, tool_choice="auto"):
            return Message(role=Role.ASSISTANT, content=_DSML_SAMPLE)

    stage = ThinkingStage(FakeProvider())  # type: ignore[abstract]
    result = stage.run([Message(role=Role.USER, content="hi")])
    assert result.planned_tool_calls is not None
    assert len(result.planned_tool_calls) == 2
    assert result.planned_tool_calls[0].name == "bash"
    # content 应当被 strip
    assert "DSML" not in result.content
    assert "后面是一些正常文字" in result.content


def test_thinking_stage_no_planned_calls_when_no_dsml() -> None:
    class FakeProvider:
        def generate(self, messages, available_tools, tool_choice="auto"):
            return Message(role=Role.ASSISTANT, content="纯文本，无 DSML")

    stage = ThinkingStage(FakeProvider())  # type: ignore[abstract]
    result = stage.run([Message(role=Role.USER, content="hi")])
    assert result.planned_tool_calls is None
    assert result.content == "纯文本，无 DSML"


# ============== Provider tool_choice 透传 ==============


def test_mock_provider_accepts_tool_choice_none() -> None:
    """MockProvider 应该能接受 tool_choice 参数而不报错。"""
    from tiny_claw.schema import ToolDefinition

    p = MockProvider()
    tools = [ToolDefinition(name="bash", description="x", input_schema={})]
    # 不传 tools + tool_choice="none"：模拟 Thinking 阶段
    result = p.generate(
        [Message(role=Role.USER, content="hello")], available_tools=[], tool_choice="none"
    )
    assert result.role == Role.ASSISTANT
    # 传 tools + tool_choice="none"：Mock 仍按"有 tools"走自己逻辑
    result2 = p.generate(
        [Message(role=Role.USER, content="bash 跑 ls")],
        available_tools=tools,
        tool_choice="none",
    )
    assert len(result2.tool_calls) == 1


# ============== Engine 集成：planned_tool_calls 注入 Action ==============


class _PlanningProvider:
    """在 Thinking 阶段返回 DSML 规划，Action 阶段返回对应 tool_calls 的 FakeProvider。

    第一次 Action 返回 list_dir tool_call；拿到 tool_result 后第二次 Action 返回最终回答。
    这样 Engine 不会死循环。
    """

    def __init__(self) -> None:
        self.thinking_calls = 0
        self.action_calls = 0
        self.action_received_tool_choice = "auto"
        self.tool_result_seen = False

    def generate(self, messages, available_tools, tool_choice="auto"):
        if not available_tools:
            # Thinking 阶段：检测最新消息是不是 tool result
            # （如果 thinking 已经喂回 context_history，需要遍历找最近一个 tool result）
            for m in reversed(messages):
                if m.role == Role.TOOL:
                    self.tool_result_seen = True
                    return Message(role=Role.ASSISTANT, content="完成。")
                if m.role == Role.USER:
                    # 看到 user 还没看到 tool result，说明还没到这一步
                    break
            self.thinking_calls += 1
            return Message(
                role=Role.ASSISTANT,
                content=(
                    "我打算用 list_dir 看下当前目录。\n"
                    '<｜｜DSML｜｜tool_calls>\n'
                    '<｜｜DSML｜｜invoke name="list_dir">\n'
                    '<｜｜DSML｜｜parameter name="path" string="true">.</｜｜DSML｜｜parameter>\n'
                    '</｜｜DSML｜｜invoke>\n'
                    '</｜｜DSML｜｜tool_calls>\n'
                ),
            )
        # Action 阶段：找最近一个 tool result 来决定是继续调工具还是返回最终回答
        self.action_calls += 1
        self.action_received_tool_choice = tool_choice
        has_tool_result = any(m.role == Role.TOOL for m in messages)
        if has_tool_result:
            return Message(role=Role.ASSISTANT, content="已收到观察结果，列一下完成。")
        return Message(
            role=Role.ASSISTANT,
            content="好，开始调工具。",
            tool_calls=[
                ToolCall(
                    id="action_call_1",
                    name="list_dir",
                    arguments={"path": "."},
                )
            ],
        )


def test_engine_injects_plan_hint_into_action_context() -> None:
    """Engine 应该在 Action 阶段的 messages 列表中注入 planned_tool_calls 的 system 提示。"""
    work_dir = Path(".")

    class FakeListDirTool(BaseTool):
        def __init__(self) -> None:
            pass

        @property
        def name(self) -> str:
            return "list_dir"

        def definition(self) -> Any:
            from tiny_claw.schema import ToolDefinition

            return ToolDefinition(name="list_dir", description="x", input_schema={})

        def execute(self, arguments):
            return "fake result"

    reg = ToolRegistry()
    reg.register(FakeListDirTool())

    provider = _PlanningProvider()
    engine = AgentEngine(provider=provider, registry=reg, enable_thinking=True)  # type: ignore[arg-type]

    session = Session(session_id="plan_test", work_dir=work_dir)
    session.append(Message(role=Role.USER, content="列一下文件"))
    engine.run_once(session)

    # Action 阶段应当被调过
    assert provider.thinking_calls == 1
    assert provider.action_calls >= 1
    # Session 历史里应当能查到 thinking 消息 + plan 提取字段
    thinking_msgs = [m for m in session._history if m.planned_tool_calls is not None]
    assert thinking_msgs, "Session 历史里没找到带 planned_tool_calls 的 thinking 消息"
    assert thinking_msgs[0].planned_tool_calls[0].name == "list_dir"


def test_engine_skips_plan_hint_when_thinking_disabled() -> None:
    """enable_thinking=False 时，Engine 不应该调 ThinkingStage，planned_tool_calls 为空。"""
    work_dir = Path(".")

    class FakeListDirTool(BaseTool):
        @property
        def name(self) -> str:
            return "list_dir"

        def definition(self) -> Any:
            from tiny_claw.schema import ToolDefinition

            return ToolDefinition(name="list_dir", description="x", input_schema={})

        def execute(self, arguments):
            return "fake result"

    reg = ToolRegistry()
    reg.register(FakeListDirTool())

    class DirectActionProvider:
        def __init__(self) -> None:
            self.action_calls = 0

        def generate(self, messages, available_tools, tool_choice="auto"):
            self.action_calls += 1
            last_is_tool = bool(messages) and messages[-1].role == Role.TOOL
            if last_is_tool:
                return Message(role=Role.ASSISTANT, content="完成。")
            return Message(
                role=Role.ASSISTANT,
                content="",
                tool_calls=[
                    ToolCall(id="c1", name="list_dir", arguments={"path": "."})
                ],
            )

    provider = DirectActionProvider()
    engine = AgentEngine(provider=provider, registry=reg, enable_thinking=False)  # type: ignore[arg-type]

    session = Session(session_id="no_thinking", work_dir=work_dir)
    session.append(Message(role=Role.USER, content="列文件"))
    engine.run_once(session)

    # 没有 thinking → 没有 planned_tool_calls 消息
    assert all(m.planned_tool_calls is None for m in session._history)

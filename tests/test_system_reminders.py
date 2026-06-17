"""System Reminders 单元测试 + 与 AgentEngine 的集成测试。

参考 docs/19-system-reminders.md。
"""

from __future__ import annotations

from pathlib import Path

from tiny_claw.engine import AgentEngine
from tiny_claw.engine.reminder import (
    ReminderInjector,
    generate_fingerprint,
)
from tiny_claw.provider import LLMProvider
from tiny_claw.reporter import Reporter
from tiny_claw.schema import Message, Role, ToolCall
from tiny_claw.session import Session
from tiny_claw.tools import BaseTool, ToolRegistry


# ============== 指纹纯逻辑测试 ==============


def test_fingerprint_stable_for_same_args() -> None:
    fp1 = generate_fingerprint("read_file", {"path": "a.txt"})
    fp2 = generate_fingerprint("read_file", {"path": "a.txt"})
    assert fp1 == fp2


def test_fingerprint_differs_for_different_args() -> None:
    fp1 = generate_fingerprint("read_file", {"path": "a.txt"})
    fp2 = generate_fingerprint("read_file", {"path": "b.txt"})
    assert fp1 != fp2


def test_fingerprint_differs_for_different_tools() -> None:
    fp1 = generate_fingerprint("read_file", {"path": "a.txt"})
    fp2 = generate_fingerprint("bash", {"path": "a.txt"})
    assert fp1 != fp2


def test_fingerprint_handles_key_order() -> None:
    """dict key 顺序不影响指纹（使用 sorted_json）。"""
    fp1 = generate_fingerprint("bash", {"a": 1, "b": 2})
    fp2 = generate_fingerprint("bash", {"b": 2, "a": 1})
    assert fp1 == fp2


# ============== ReminderInjector 行为契约测试 ==============


def test_check_inject_passthrough_on_success() -> None:
    r = ReminderInjector(fail_threshold=3)
    # 先积累 2 次失败
    r.check_and_inject("read_file", {"path": "x"}, is_error=True)
    r.check_and_inject("read_file", {"path": "x"}, is_error=True)
    # 成功清空
    out = r.check_and_inject("read_file", {"path": "x"}, is_error=False)
    assert out is None
    # 验证计数器已清空
    assert r._failure_counts == {}


def test_check_inject_passthrough_below_threshold() -> None:
    r = ReminderInjector(fail_threshold=3)
    assert r.check_and_inject("read_file", {"path": "x"}, is_error=True) is None
    assert r.check_and_inject("read_file", {"path": "x"}, is_error=True) is None


def test_check_inject_returns_user_message_at_threshold() -> None:
    r = ReminderInjector(fail_threshold=3)
    r.check_and_inject("read_file", {"path": "x"}, is_error=True)
    r.check_and_inject("read_file", {"path": "x"}, is_error=True)
    msg = r.check_and_inject("read_file", {"path": "x"}, is_error=True)
    assert msg is not None
    assert msg.role == Role.USER
    assert "[SYSTEM REMINDER 警告]" in msg.content


def test_check_inject_message_includes_tool_name_and_count() -> None:
    r = ReminderInjector(fail_threshold=3)
    for _ in range(3):
        m = r.check_and_inject("edit_file", {"path": "x"}, is_error=True)
    assert m is not None
    assert "edit_file" in m.content
    assert "3" in m.content


def test_check_inject_resets_on_success_between_failures() -> None:
    r = ReminderInjector(fail_threshold=3)
    # 失败 2 次
    r.check_and_inject("read_file", {"p": "x"}, is_error=True)
    r.check_and_inject("read_file", {"p": "x"}, is_error=True)
    # 成功
    r.check_and_inject("read_file", {"p": "x"}, is_error=False)
    # 再失败 2 次：不应触发
    assert r.check_and_inject("read_file", {"p": "x"}, is_error=True) is None
    assert r.check_and_inject("read_file", {"p": "x"}, is_error=True) is None


def test_check_inject_independent_per_fingerprint() -> None:
    """不同指纹（不同 args）独立计数。"""
    r = ReminderInjector(fail_threshold=3)
    # read_file a.txt 失败 2 次
    r.check_and_inject("read_file", {"p": "a.txt"}, is_error=True)
    r.check_and_inject("read_file", {"p": "a.txt"}, is_error=True)
    # read_file b.txt 失败 3 次：触发
    m = r.check_and_inject("read_file", {"p": "b.txt"}, is_error=True)
    assert m is None  # 第 1 次
    m = r.check_and_inject("read_file", {"p": "b.txt"}, is_error=True)
    assert m is None  # 第 2 次
    m = r.check_and_inject("read_file", {"p": "b.txt"}, is_error=True)
    assert m is not None  # 第 3 次


def test_check_inject_threshold_must_be_positive() -> None:
    import pytest

    with pytest.raises(ValueError):
        ReminderInjector(fail_threshold=0)


# ============== 与 AgentEngine 的集成测试 ==============


class FailingReadFileTool(BaseTool):
    """read_file 永远 FileNotFoundError，模拟"永远走不通的死路"。"""

    @property
    def name(self) -> str:
        return "read_file"

    def definition(self):  # type: ignore[override]
        from tiny_claw.schema import ToolDefinition

        return ToolDefinition(
            name=self.name, description="d", input_schema={"type": "object"}
        )

    def execute(self, arguments: dict) -> str:
        raise FileNotFoundError("No such file or directory: 'missing.txt'")


class StubDoomProvider(LLMProvider):
    """永远发同一个 read_file 调用，直到 Engine 不再 produce tool_calls 为止。"""

    def __init__(self) -> None:
        self.captured: list[list[Message]] = []
        self._turn = 0

    def generate(self, messages, available_tools):
        self.captured.append([Message(role=m.role, content=m.content, tool_call_id=m.tool_call_id) for m in messages])
        self._turn += 1
        if self._turn >= 8:  # 安全熔断
            return Message(role=Role.ASSISTANT, content="I give up")
        return Message(
            role=Role.ASSISTANT,
            content="read again",
            tool_calls=[
                ToolCall(
                    id=f"call_{self._turn}",
                    name="read_file",
                    arguments={"path": "missing.txt"},
                )
            ],
        )


class NoopReporter(Reporter):
    def on_thinking(self) -> None: ...
    def on_tool_call(self, tool_name: str, arguments: dict) -> None: ...
    def on_tool_result(self, tool_name: str, output: str, is_error: bool) -> None: ...
    def on_message(self, content: str) -> None: ...


def test_engine_appends_reminder_to_session_after_repeated_failures(tmp_path: Path) -> None:
    """集成：连续 3 次失败的 read_file 调用后，session 末尾出现 [SYSTEM REMINDER 警告]。"""
    registry = ToolRegistry()
    registry.register(FailingReadFileTool())

    provider = StubDoomProvider()
    engine = AgentEngine(
        provider=provider,
        registry=registry,
        enable_thinking=False,
        reminder=ReminderInjector(fail_threshold=3),
    )

    session = Session(session_id="doom", work_dir=tmp_path)
    session.append(Message(role=Role.USER, content="read missing.txt"))
    engine.run_once(session, reporter=NoopReporter())

    # Session 末尾应包含 reminder 消息
    history = session._history
    last = history[-1]
    assert last.role == Role.USER
    assert "[SYSTEM REMINDER 警告]" in last.content
    # 验证 reminder 出现在第 3 次失败之后
    # 历史结构：user_prompt, a1(call_1), r1(call_1 tool), a2(call_2), r2(call_2 tool),
    #            a3(call_3), r3(call_3 tool), reminder, a4(call_4), r4(call_4 tool), reminder, ...
    reminder_indices = [
        i for i, m in enumerate(history) if "[SYSTEM REMINDER 警告]" in m.content
    ]
    assert len(reminder_indices) >= 1


def test_engine_does_not_inject_reminder_below_threshold(tmp_path: Path) -> None:
    """集成：连续失败 2 次（< 3 阈值）时，session 末尾不应有 reminder。"""
    registry = ToolRegistry()
    registry.register(FailingReadFileTool())

    # 准备一个跑 2 次后放弃的 provider
    class TwiceThenGiveUp(LLMProvider):
        def __init__(self) -> None:
            self._turn = 0

        def generate(self, messages, available_tools):
            self._turn += 1
            if self._turn > 2:
                return Message(role=Role.ASSISTANT, content="done")
            return Message(
                role=Role.ASSISTANT,
                content="read",
                tool_calls=[
                    ToolCall(
                        id=f"call_{self._turn}",
                        name="read_file",
                        arguments={"path": "missing.txt"},
                    )
                ],
            )

    engine = AgentEngine(
        provider=TwiceThenGiveUp(),
        registry=registry,
        enable_thinking=False,
        reminder=ReminderInjector(fail_threshold=3),
    )
    session = Session(session_id="under", work_dir=tmp_path)
    session.append(Message(role=Role.USER, content="read missing.txt"))
    engine.run_once(session, reporter=NoopReporter())

    # session 中不应出现 reminder
    assert not any(
        "[SYSTEM REMINDER 警告]" in m.content for m in session._history
    )

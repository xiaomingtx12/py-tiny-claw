"""Context Compactor 单元测试 + 与 AgentEngine 的集成测试。

参考 docs/16-context-compaction.md。
"""

from __future__ import annotations

import json
import threading
from pathlib import Path

from tiny_claw.context import Compactor
from tiny_claw.engine import AgentEngine
from tiny_claw.provider import LLMProvider
from tiny_claw.reporter import Reporter
from tiny_claw.schema import Message, Role, ToolCall, ToolDefinition
from tiny_claw.session import Session
from tiny_claw.tools import BaseTool, ToolRegistry


# ============== Compactor 纯逻辑测试 ==============


def _make_long_content(size: int) -> str:
    return "X" * size


def test_compactor_below_threshold_passthrough() -> None:
    c = Compactor(max_chars=10_000, retain_last_msgs=6)
    msgs = [
        Message(role=Role.SYSTEM, content="sys"),
        Message(role=Role.USER, content="u1"),
        Message(role=Role.ASSISTANT, content="a1"),
    ]
    out = c.compact(msgs)
    # 浅比较：content 与 role 不变
    assert [m.content for m in out] == [m.content for m in msgs]
    assert [m.role for m in out] == [m.role for m in msgs]


def test_compactor_disabled_when_max_chars_non_positive() -> None:
    c = Compactor(max_chars=0, retain_last_msgs=0)
    msgs = [
        Message(role=Role.USER, content="x" * 5000, tool_call_id="call_old"),
    ]
    out = c.compact(msgs)
    assert out[0].content == msgs[0].content  # 完全透传


def test_compactor_masks_old_tool_result() -> None:
    c = Compactor(max_chars=500, retain_last_msgs=2)
    # 5 条历史，但只保护最后 2 条
    msgs = [
        Message(role=Role.SYSTEM, content="sys"),
        Message(role=Role.USER, content="u1"),
        Message(role=Role.ASSISTANT, content="a1"),
        Message(role=Role.USER, content=_make_long_content(800), tool_call_id="call_old"),
        Message(role=Role.ASSISTANT, content="a2"),
        Message(role=Role.USER, content="recent_long_" + "Y" * 800, tool_call_id="call_new"),
    ]
    out = c.compact(msgs)
    # 远期的 ToolResult 被掩码
    assert "原始长度" in out[3].content
    # tool_call_id 保留
    assert out[3].tool_call_id == "call_old"


def test_compactor_head_tail_truncates_recent_tool_result() -> None:
    c = Compactor(max_chars=500, retain_last_msgs=10)
    big = "HEAD" + ("M" * 5000) + "TAIL"
    msgs = [
        Message(role=Role.SYSTEM, content="sys"),
        Message(role=Role.USER, content=big, tool_call_id="call_recent"),
    ]
    out = c.compact(msgs)
    body = out[1].content
    # 保留头部与尾部
    assert body.startswith("HEAD")
    assert body.endswith("TAIL")
    # 中间被截断
    assert "已被系统截断" in body
    # tool_call_id 保留
    assert out[1].tool_call_id == "call_recent"


def test_compactor_folds_old_assistant_text() -> None:
    c = Compactor(max_chars=500, retain_last_msgs=2)
    msgs = [
        Message(role=Role.SYSTEM, content="sys"),
        Message(role=Role.ASSISTANT, content="thinking " * 100),  # 远期
        Message(role=Role.USER, content="u"),
        Message(role=Role.ASSISTANT, content="recent " * 100),  # 短期
    ]
    out = c.compact(msgs)
    assert "已折叠" in out[1].content
    # 短期不折叠（100 * 7 = 700 > 200 阈值，但属于 working memory 内）
    # 注意：折叠阈值是 200，"recent " * 100 = 700 字符，处于 working memory 内不应折叠
    assert "已折叠" not in out[3].content


def test_compactor_protects_system_prompt() -> None:
    c = Compactor(max_chars=10, retain_last_msgs=2)
    long_sys = "S" * 1000
    msgs = [
        Message(role=Role.SYSTEM, content=long_sys),
        Message(role=Role.USER, content="u1"),
        Message(role=Role.ASSISTANT, content="a1"),
    ]
    out = c.compact(msgs)
    # System Prompt 一字不动
    assert out[0].content == long_sys


def test_compactor_preserves_old_tool_call_intent() -> None:
    c = Compactor(max_chars=500, retain_last_msgs=1)
    tc = ToolCall(id="call_abc", name="read_file", arguments={"path": "big.txt"})
    msgs = [
        Message(role=Role.SYSTEM, content="sys"),
        Message(
            role=Role.ASSISTANT,
            content="I will read the file",
            tool_calls=[tc],
        ),
        Message(role=Role.USER, content="recent " * 100, tool_call_id="call_xyz"),
    ]
    out = c.compact(msgs)
    # Assistant 远期，但 ToolCall 不能丢
    assert len(out[1].tool_calls) == 1
    assert out[1].tool_calls[0].id == "call_abc"
    assert out[1].tool_calls[0].name == "read_file"
    # tool_call_id 也保留
    assert out[2].tool_call_id == "call_xyz"


def test_compactor_estimate_length_includes_tool_calls() -> None:
    c = Compactor()
    tc = ToolCall(id="call_1", name="read_file", arguments={"path": "a.txt"})
    msgs = [
        Message(role=Role.ASSISTANT, content="hi", tool_calls=[tc]),
    ]
    expected = len("hi") + len("read_file") + len(json.dumps({"path": "a.txt"}))
    assert c.estimate_length(msgs) == expected


def test_compactor_does_not_mutate_input() -> None:
    c = Compactor(max_chars=200, retain_last_msgs=1)
    long_text = "A" * 2000
    msgs = [
        Message(role=Role.SYSTEM, content="sys"),
        Message(role=Role.USER, content=long_text, tool_call_id="call_old"),
        Message(role=Role.USER, content="recent " * 500, tool_call_id="call_new"),
    ]
    # 记录原始引用
    original_old_content = msgs[1].content
    original_recent_content = msgs[2].content
    c.compact(msgs)
    # 原列表不应被修改
    assert msgs[1].content == original_old_content
    assert msgs[2].content == original_recent_content


# ============== 与 AgentEngine 的集成测试 ==============


class CapturingProvider(LLMProvider):
    """记录每次 generate 收到的 messages，并返回受控响应。"""

    def __init__(self, replies: list[Message]) -> None:
        self.replies = replies
        self.calls: list[list[Message]] = []
        self._idx = 0
        self._lock = threading.Lock()

    def generate(self, messages, available_tools):
        with self._lock:
            # 仅做深拷贝快照，避免列表内容被外部修改影响断言
            snapshot = [Message(role=m.role, content=m.content, tool_call_id=m.tool_call_id) for m in messages]
            self.calls.append(snapshot)
            if self._idx >= len(self.replies):
                # 防御性兜底
                reply = Message(role=Role.ASSISTANT, content="(no more)")
            else:
                reply = self.replies[self._idx]
            self._idx += 1
            return reply


class StaticReadFileTool(BaseTool):
    """返回受控（可任意大）输出的 read_file 工具。"""

    def __init__(self, output: str) -> None:
        self._output = output

    @property
    def name(self) -> str:
        return "read_file"

    def definition(self) -> ToolDefinition:
        return ToolDefinition(
            name=self.name,
            description="Returns a fixed large output",
            input_schema={"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]},
        )

    def execute(self, arguments: dict) -> str:
        return self._output


class SpyReporter(Reporter):
    def __init__(self) -> None:
        self.messages: list[str] = []

    def on_thinking(self) -> None: ...

    def on_tool_call(self, tool_name: str, arguments: dict) -> None: ...

    def on_tool_result(self, tool_name: str, output: str, is_error: bool) -> None: ...

    def on_message(self, content: str) -> None:
        self.messages.append(content)


def test_engine_with_compactor_truncates_protected_recent_tool_result(tmp_path: Path) -> None:
    """短保护区内的超长 ToolResult 走掐头去尾：Provider 收到的 content 已被截断。"""
    big_output = "HEAD" + ("M" * 5000) + "TAIL"
    tool = StaticReadFileTool(big_output)
    registry = ToolRegistry()
    registry.register(tool)

    # Mock provider 计划：第一次 Thinking → 第一次 Action 发 read_file → 第二次 Action 收尾
    big_tc = ToolCall(id="call_1", name="read_file", arguments={"path": "x.txt"})
    replies = [
        Message(role=Role.ASSISTANT, content="thinking phase"),  # thinking
        Message(role=Role.ASSISTANT, content="I'll read", tool_calls=[big_tc]),  # action
        Message(role=Role.ASSISTANT, content="All done"),  # final action
    ]
    provider = CapturingProvider(replies)

    # max_chars 设小，迫使第二道防线触发
    compactor = Compactor(max_chars=500, retain_last_msgs=10)
    engine = AgentEngine(
        provider=provider,
        registry=registry,
        enable_thinking=True,
        compactor=compactor,
    )

    session = Session(session_id="oom_test", work_dir=tmp_path)
    session.append(Message(role=Role.USER, content="read x.txt"))
    engine.run_once(session, reporter=SpyReporter())

    # 第二次 Action 调用 (index=2) 应当看到被掐头去尾的 ToolResult
    # provider.calls[0] = thinking
    # provider.calls[1] = action 1（尚未执行工具）
    # provider.calls[2] = action 2（看到 read_file 结果）
    second_action = provider.calls[2]
    tool_result_msg = next(m for m in second_action if m.role == Role.USER and m.tool_call_id)
    assert "已被系统截断" in tool_result_msg.content
    assert tool_result_msg.content.startswith("HEAD")
    assert tool_result_msg.content.endswith("TAIL")
    # Session 中仍保留全量
    full_history = session._history
    last_tool = next(m for m in reversed(full_history) if m.role == Role.USER and m.tool_call_id)
    assert last_tool.content == big_output


def test_engine_with_compactor_masks_old_tool_result_in_working_memory(tmp_path: Path) -> None:
    """当 ToolResult 在 Engine 提交的 working memory 内但处于 compactor 远期位置时，被掩码。

    设计：构造 working memory 顺序 [a1, call_1, t2]，让 compactor.retain_last_msgs=1
    时 i=0,1 都属于"远期"，call_1 被掩码。

    为避免 Engine 内部 working memory 截断（orphan-check）的干扰，我们直接调用
    Compactor.compact() 验证；与 Engine 的协作通过 test_engine_with_compactor_truncates_protected_recent_tool_result
    等其他用例已验证。
    """
    big_output = "Z" * 3000
    tc = ToolCall(id="call_1", name="read_file", arguments={"path": "x.txt"})
    msgs = [
        Message(role=Role.SYSTEM, content="sys"),
        Message(role=Role.ASSISTANT, content="I will read", tool_calls=[tc]),  # 远期 0
        Message(role=Role.USER, content=big_output, tool_call_id="call_1"),  # 远期 1
        Message(role=Role.ASSISTANT, content="thinking2"),  # 短期 i>=protect_start
    ]
    compactor = Compactor(max_chars=200, retain_last_msgs=1)
    out = compactor.compact(msgs)
    # 远期 ToolResult 被掩码
    assert "原始长度" in out[2].content
    # 远期 Assistant 短文本无需折叠（< 阈值），原样保留
    assert out[1].content == "I will read"
    # 短期 Assistant 保留
    assert out[3].content == "thinking2"
    # System 不动
    assert out[0].content == "sys"
    # tool_calls 完整保留
    assert out[1].tool_calls[0].id == "call_1"
    # tool_call_id 完整保留
    assert out[2].tool_call_id == "call_1"


def test_engine_without_compactor_is_unchanged(tmp_path: Path) -> None:
    """不传 compactor 时，Provider 收到的 content 应等于 Session 中存储的 content。"""
    big_output = "ABC" * 1000
    tool = StaticReadFileTool(big_output)
    registry = ToolRegistry()
    registry.register(tool)

    big_tc = ToolCall(id="call_1", name="read_file", arguments={"path": "x.txt"})
    replies = [
        Message(role=Role.ASSISTANT, content="thinking"),
        Message(role=Role.ASSISTANT, content="read", tool_calls=[big_tc]),
        Message(role=Role.ASSISTANT, content="done"),
    ]
    provider = CapturingProvider(replies)
    engine = AgentEngine(
        provider=provider,
        registry=registry,
        enable_thinking=True,
        compactor=None,  # 显式不传
    )

    session = Session(session_id="no_compact", work_dir=tmp_path)
    session.append(Message(role=Role.USER, content="read x.txt"))
    engine.run_once(session, reporter=SpyReporter())

    second_action = provider.calls[2]
    tool_result_msg = next(m for m in second_action if m.role == Role.USER and m.tool_call_id)
    assert tool_result_msg.content == big_output

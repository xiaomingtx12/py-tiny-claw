"""Error Recovery 单元测试 + 与 AgentEngine 的集成测试。

参考 docs/18-error-recovery.md。
"""

from __future__ import annotations

from pathlib import Path

from tiny_claw.context import RecoveryManager
from tiny_claw.engine import AgentEngine
from tiny_claw.provider import LLMProvider
from tiny_claw.reporter import Reporter
from tiny_claw.schema import Message, Role, ToolCall
from tiny_claw.session import Session
from tiny_claw.tools import BaseTool, ToolRegistry


# ============== RecoveryManager 纯逻辑测试 ==============


def test_recovery_passthrough_unknown_error() -> None:
    r = RecoveryManager()
    out = r.analyze_and_inject("edit_file", "Some random error XYZ")
    assert out == "Some random error XYZ"
    assert "[系统救援指南]" not in out


def test_recovery_passthrough_when_empty() -> None:
    r = RecoveryManager()
    assert r.analyze_and_inject("edit_file", "") == ""


def test_recovery_edit_file_old_text_not_found() -> None:
    r = RecoveryManager()
    out = r.analyze_and_inject("edit_file", "在文件中未找到 old_text，请先调用 read_file")
    assert "[系统救援指南]" in out
    assert "read_file" in out


def test_recovery_edit_file_multiple_matches() -> None:
    r = RecoveryManager()
    out = r.analyze_and_inject(
        "edit_file", "old_text 匹配到了多处，请提供更多的上下文"
    )
    assert "[系统救援指南]" in out
    assert "上下文" in out


def test_recovery_read_file_not_found() -> None:
    r = RecoveryManager()
    out = r.analyze_and_inject("read_file", "[Errno 2] No such file or directory: 'foo.txt'")
    assert "[系统救援指南]" in out
    assert "ls" in out or "find" in out


def test_recovery_write_file_not_found() -> None:
    r = RecoveryManager()
    out = r.analyze_and_inject("write_file", "No such file or directory: 'foo.txt'")
    assert "[系统救援指南]" in out


def test_recovery_read_file_permission_denied() -> None:
    r = RecoveryManager()
    out = r.analyze_and_inject("read_file", "Permission denied: '/etc/shadow'")
    assert "[系统救援指南]" in out
    assert "权限" in out


def test_recovery_bash_command_not_found() -> None:
    r = RecoveryManager()
    out = r.analyze_and_inject("bash", "sh: foo-bar: command not found")
    assert "[系统救援指南]" in out
    assert "替代" in out or "安装" in out


def test_recovery_bash_timeout() -> None:
    r = RecoveryManager()
    out = r.analyze_and_inject("bash", "[警告: 命令执行超时(30s)，已被系统强制终止]")
    assert "[系统救援指南]" in out
    assert "后台" in out


def test_recovery_bash_syntax_error() -> None:
    r = RecoveryManager()
    out = r.analyze_and_inject("bash", "Syntax error: Unterminated quoted string")
    assert "[系统救援指南]" in out
    assert "引号" in out or "转义" in out


def test_recovery_unknown_tool_name_passthrough() -> None:
    r = RecoveryManager()
    out = r.analyze_and_inject("nonexistent_tool", "any error")
    assert out == "any error"


def test_recovery_preserves_original_error_text() -> None:
    """增强后的内容必须包含原始错误文本，方便模型交叉确认。"""
    r = RecoveryManager()
    original = "在文件中未找到 old_text，请先调用 read_file 仔细确认文件内容和缩进"
    out = r.analyze_and_inject("edit_file", original)
    assert original in out
    assert "[系统救援指南]" in out


# ============== 与 AgentEngine 的集成测试 ==============


class FailingReadFileTool(BaseTool):
    """read_file 工具：读不存在的文件时抛 FileNotFoundError。"""

    @property
    def name(self) -> str:
        return "read_file"

    def definition(self):  # type: ignore[override]
        from tiny_claw.schema import ToolDefinition

        return ToolDefinition(
            name=self.name, description="d", input_schema={"type": "object"}
        )

    def execute(self, arguments: dict) -> str:
        raise FileNotFoundError("missing.txt")


class StubProvider(LLMProvider):
    """只回两次：第一次 action（read_file 失败），第二次 done。"""

    def __init__(self) -> None:
        self.captured: list[list[Message]] = []
        self._idx = 0
        self._replies = [
            Message(
                role=Role.ASSISTANT,
                content="read it",
                tool_calls=[
                    ToolCall(
                        id="call_1",
                        name="read_file",
                        arguments={"path": "missing.txt"},
                    )
                ],
            ),
            Message(role=Role.ASSISTANT, content="done"),
        ]

    def generate(self, messages, available_tools):
        self.captured.append([Message(role=m.role, content=m.content, tool_call_id=m.tool_call_id) for m in messages])
        reply = self._replies[self._idx] if self._idx < len(self._replies) else Message(role=Role.ASSISTANT, content="(end)")
        self._idx += 1
        return reply


class NoopReporter(Reporter):
    def on_thinking(self) -> None: ...
    def on_tool_call(self, tool_name: str, arguments: dict) -> None: ...
    def on_tool_result(self, tool_name: str, output: str, is_error: bool) -> None: ...
    def on_message(self, content: str) -> None: ...


def test_engine_passes_recovery_hint_to_provider(tmp_path: Path) -> None:
    """集成：故意走失败路径，验证 Provider 收到的 ToolResult 含 [系统救援指南]。"""
    registry = ToolRegistry()
    registry.register(FailingReadFileTool())

    provider = StubProvider()
    engine = AgentEngine(
        provider=provider,
        registry=registry,
        enable_thinking=False,
    )

    session = Session(session_id="recov", work_dir=tmp_path)
    session.append(Message(role=Role.USER, content="read missing.txt"))
    engine.run_once(session, reporter=NoopReporter())

    # Provider 第二次 generate 时，能看到 read_file 的 ToolResult
    # StubProvider.captured[0] = action 1（还没看到工具结果）
    # StubProvider.captured[1] = action 2（看到 read_file 失败结果）
    final_call = provider.captured[1]
    tool_result = next(
        m for m in final_call if m.role == Role.USER and m.tool_call_id == "call_1"
    )
    # 原始错误（FileNotFoundError 会带 "[Errno 2] No such file or directory"）
    # 增强后应包含 [系统救援指南]
    assert "[系统救援指南]" in tool_result.content
    assert "ls" in tool_result.content or "find" in tool_result.content

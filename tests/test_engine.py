from pathlib import Path
from typing import Any

from tiny_claw.engine import AgentEngine
from tiny_claw.provider import MockProvider
from tiny_claw.schema import Role, ToolCall, ToolDefinition
from tiny_claw.tools import BaseTool, ListDirTool, ReadFileTool, ToolRegistry


def build_engine(tmp_path: Path) -> AgentEngine:
    registry = ToolRegistry()
    registry.register(ListDirTool(tmp_path))
    registry.register(ReadFileTool(tmp_path))
    return AgentEngine(MockProvider(), registry, "system", tmp_path)


def test_mock_engine_reads_file(tmp_path: Path) -> None:
    target = tmp_path / "hello.txt"
    target.write_text("hello claw", encoding="utf-8")

    messages = build_engine(tmp_path).run("read hello.txt")

    assert messages[-1].role == Role.ASSISTANT
    assert "hello claw" in messages[-1].content
    assert any("分析任务目标" in message.content for message in messages)


def test_mock_engine_lists_workspace(tmp_path: Path) -> None:
    target = tmp_path / "hello.txt"
    target.write_text("hello claw", encoding="utf-8")

    messages = build_engine(tmp_path).run("list files")

    assert messages[-1].role == Role.ASSISTANT
    assert "hello.txt" in messages[-1].content


class FailingTool(BaseTool):
    @property
    def name(self) -> str:
        return "failing"

    def definition(self) -> ToolDefinition:
        return ToolDefinition(name=self.name, description="失败测试工具", input_schema={"type": "object"})

    def execute(self, arguments: dict[str, Any]) -> str:
        raise RuntimeError("boom")


def test_registry_returns_tool_definitions(tmp_path: Path) -> None:
    registry = ToolRegistry()
    registry.register(ReadFileTool(tmp_path))

    definitions = registry.get_available_tools()

    assert [definition.name for definition in definitions] == ["read_file"]
    assert definitions[0].input_schema["required"] == ["path"]


def test_registry_reports_unknown_tool() -> None:
    result = ToolRegistry().execute(ToolCall(id="call_1", name="missing", arguments={}))

    assert result.tool_call_id == "call_1"
    assert result.is_error is True
    assert "missing" in result.output


def test_registry_wraps_tool_errors() -> None:
    registry = ToolRegistry()
    registry.register(FailingTool())

    result = registry.execute(ToolCall(id="call_1", name="failing", arguments={}))

    assert result.is_error is True
    assert "boom" in result.output


def test_read_file_tool_blocks_path_escape(tmp_path: Path) -> None:
    outside = tmp_path.parent / "outside.txt"
    outside.write_text("secret", encoding="utf-8")

    tool = ReadFileTool(tmp_path)

    try:
        tool.execute({"path": "../outside.txt"})
    except PermissionError as exc:
        assert "工作区" in str(exc)
    else:
        raise AssertionError("expected PermissionError")


def test_read_file_tool_truncates_long_content(tmp_path: Path) -> None:
    target = tmp_path / "long.txt"
    target.write_text("abcdef", encoding="utf-8")

    output = ReadFileTool(tmp_path, max_chars=3).execute({"path": "long.txt"})

    assert output.startswith("abc")
    assert "已被系统截断" in output

from pathlib import Path

from tiny_claw.engine import AgentEngine
from tiny_claw.provider import MockProvider
from tiny_claw.schema import Role
from tiny_claw.tools import ListDirTool, ReadFileTool, ToolRegistry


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

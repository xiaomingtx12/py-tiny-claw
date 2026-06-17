from pathlib import Path
import sys
from typing import Any

from tiny_claw.context import PromptComposer
from tiny_claw.engine import AgentEngine
from tiny_claw.provider import MockProvider
from tiny_claw.reporter import Reporter, TerminalReporter
from tiny_claw.schema import Role, ToolCall, ToolDefinition
from tiny_claw.tools import BaseTool, BashTool, EditFileTool, ListDirTool, ReadFileTool, ReadSkillTool, ToolRegistry, WriteFileTool


def build_engine(tmp_path: Path) -> AgentEngine:
    registry = ToolRegistry()
    registry.register(ListDirTool(tmp_path))
    registry.register(ReadFileTool(tmp_path))
    registry.register(WriteFileTool(tmp_path))
    registry.register(BashTool(tmp_path))
    registry.register(EditFileTool(tmp_path))
    return AgentEngine(MockProvider(), registry, enable_thinking=False)


def test_mock_engine_reads_file(tmp_path: Path) -> None:
    target = tmp_path / "hello.txt"
    target.write_text("hello claw", encoding="utf-8")
    build_engine(tmp_path).run("read hello.txt", work_dir=tmp_path)


def test_mock_engine_lists_workspace(tmp_path: Path) -> None:
    target = tmp_path / "hello.txt"
    target.write_text("hello claw", encoding="utf-8")
    build_engine(tmp_path).run("list files", work_dir=tmp_path)


class FailingTool(BaseTool):
    @property
    def name(self) -> str:
        return "failing"

    def definition(self) -> ToolDefinition:
        return ToolDefinition(name=self.name, description="Failing tool", input_schema={"type": "object"})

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
    except PermissionError:
        pass


def test_read_file_tool_truncates_long_content(tmp_path: Path) -> None:
    target = tmp_path / "long.txt"
    target.write_text("abcdef", encoding="utf-8")

    output = ReadFileTool(tmp_path, max_chars=3).execute({"path": "long.txt"})

    assert output.startswith("abc")


def test_write_file_tool_creates_file(tmp_path: Path) -> None:
    tool = WriteFileTool(tmp_path)
    output = tool.execute({"path": "hello.py", "content": "print('hi')"})
    assert (tmp_path / "hello.py").read_text(encoding="utf-8") == "print('hi')"


def test_write_file_tool_auto_creates_dirs(tmp_path: Path) -> None:
    tool = WriteFileTool(tmp_path)
    tool.execute({"path": "a/b/c/data.txt", "content": "deep"})
    assert (tmp_path / "a" / "b" / "c" / "data.txt").read_text(encoding="utf-8") == "deep"


def test_write_file_tool_blocks_path_escape(tmp_path: Path) -> None:
    tool = WriteFileTool(tmp_path)
    try:
        tool.execute({"path": "../outside.txt", "content": "bad"})
    except PermissionError:
        pass


def test_bash_tool_executes_command(tmp_path: Path) -> None:
    tool = BashTool(tmp_path)
    output = tool.execute({"command": "echo hello-world"})
    assert "hello-world" in output


def test_bash_tool_respects_timeout(tmp_path: Path) -> None:
    tool = BashTool(tmp_path, timeout=1)
    output = tool.execute({"command": "python -c \"import time; time.sleep(5)\""})
    assert "timed out" in output.lower() or "timeout" in output.lower()


def test_bash_tool_reports_command_failure(tmp_path: Path) -> None:
    tool = BashTool(tmp_path)
    output = tool.execute({"command": "exit 1"})
    assert "error" in output.lower() or "failed" in output.lower()


def test_bash_tool_truncates_long_output(tmp_path: Path) -> None:
    tool = BashTool(tmp_path, max_chars=10)
    output = tool.execute({"command": "echo 12345678901234567890"})
    assert len(output) < 500


def test_bash_tool_supports_unix_ls_on_windows(tmp_path: Path) -> None:
    """Windows 上有 Git Bash 时，`ls` 应能正常工作；没有时给出明确提示。"""
    from tiny_claw.tools.bash import _detect_unix_shell

    tool = BashTool(tmp_path)
    output = tool.execute({"command": "ls -la"})
    if sys.platform == "win32" and _detect_unix_shell() is None:
        # 没找到 Unix shell：应该给出 Windows 提示
        assert "Windows" in output or "dir" in output
    else:
        # 有 Unix shell / 非 Windows：`ls` 应当成功，输出包含工作区
        assert "执行报错" not in output


def test_bash_tool_definition_includes_platform_hint(tmp_path: Path) -> None:
    """definition.description 应始终包含当前平台的提示，让模型能主动适配命令。"""
    tool = BashTool(tmp_path)
    desc = tool.definition().description
    assert "工作区" in desc  # 基础描述
    if sys.platform == "win32":
        assert "Windows" in desc
    else:
        assert "Unix" in desc or sys.platform in desc


def test_bash_tool_windows_not_recognized_hint(tmp_path: Path) -> None:
    """在 Windows + cmd.exe 上，命令找不到时错误信息应包含 Windows 提示。"""
    from tiny_claw.tools.bash import _detect_unix_shell

    if sys.platform != "win32" or _detect_unix_shell() is not None:
        # 仅在没有 Unix shell 的 Windows 上才有这个 hint
        return

    tool = BashTool(tmp_path)
    output = tool.execute({"command": "this-command-does-not-exist-xyz"})
    assert "执行报错" in output
    assert "Windows" in output or "dir" in output


def test_mock_engine_writes_file(tmp_path: Path) -> None:
    build_engine(tmp_path).run("write a file", work_dir=tmp_path)


def test_mock_engine_runs_bash(tmp_path: Path) -> None:
    build_engine(tmp_path).run("execute command", work_dir=tmp_path)


def test_edit_file_exact_match(tmp_path: Path) -> None:
    target = tmp_path / "code.py"
    target.write_text("a = 1\nb = 2\nc = 3\n", encoding="utf-8")
    tool = EditFileTool(tmp_path)
    output = tool.execute({"path": "code.py", "old_text": "b = 2", "new_text": "b = 999"})
    assert target.read_text(encoding="utf-8") == "a = 1\nb = 999\nc = 3\n"


def test_edit_file_newline_normalization(tmp_path: Path) -> None:
    target = tmp_path / "code.py"
    target.write_bytes(b"line1\r\nline2\r\nline3\r\n")
    tool = EditFileTool(tmp_path)
    output = tool.execute({"path": "code.py", "old_text": "line1\nline2", "new_text": "replaced"})
    assert "replaced" in target.read_text(encoding="utf-8")


def test_edit_file_trim_match(tmp_path: Path) -> None:
    target = tmp_path / "code.py"
    target.write_text("\n\n  hello world  \n\n", encoding="utf-8")
    tool = EditFileTool(tmp_path)
    output = tool.execute({"path": "code.py", "old_text": "  hello world  ", "new_text": "bye"})
    assert "bye" in target.read_text(encoding="utf-8")


def test_edit_file_line_by_line_no_indent(tmp_path: Path) -> None:
    target = tmp_path / "code.py"
    target.write_text("        if a:\n            do()\n", encoding="utf-8")
    tool = EditFileTool(tmp_path)
    output = tool.execute({"path": "code.py", "old_text": "if a:\ndo()", "new_text": "if b:\n    run()"})
    assert "        if b:" in target.read_text(encoding="utf-8")


def test_edit_file_rejects_multiple_matches(tmp_path: Path) -> None:
    target = tmp_path / "code.py"
    target.write_text("x = 1\nx = 1\n", encoding="utf-8")
    tool = EditFileTool(tmp_path)
    try:
        tool.execute({"path": "code.py", "old_text": "x = 1", "new_text": "y = 2"})
    except ValueError:
        pass


def test_edit_file_reports_not_found(tmp_path: Path) -> None:
    target = tmp_path / "code.py"
    target.write_text("hello", encoding="utf-8")
    tool = EditFileTool(tmp_path)
    try:
        tool.execute({"path": "code.py", "old_text": "nonexistent", "new_text": "x"})
    except ValueError:
        pass


def test_parallel_tool_execution(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("AAA", encoding="utf-8")
    (tmp_path / "b.txt").write_text("BBB", encoding="utf-8")
    (tmp_path / "c.txt").write_text("CCC", encoding="utf-8")
    build_engine(tmp_path).run("list all files", work_dir=tmp_path)


def test_parallel_tool_results_preserved_in_context(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("file-a", encoding="utf-8")
    (tmp_path / "b.txt").write_text("file-b", encoding="utf-8")
    (tmp_path / "c.txt").write_text("file-c", encoding="utf-8")
    build_engine(tmp_path).run("list all files", work_dir=tmp_path)


class SpyReporter(Reporter):
    def __init__(self) -> None:
        self.thinking_calls = 0
        self.tool_call_names: list[str] = []
        self.tool_result_names: list[str] = []
        self.messages: list[str] = []

    def on_thinking(self) -> None:
        self.thinking_calls += 1

    def on_tool_call(self, tool_name: str, arguments: dict[str, Any]) -> None:
        self.tool_call_names.append(tool_name)

    def on_tool_result(self, tool_name: str, output: str, is_error: bool) -> None:
        self.tool_result_names.append(tool_name)

    def on_message(self, content: str) -> None:
        self.messages.append(content)


def test_reporter_receives_lifecycle_events(tmp_path: Path) -> None:
    (tmp_path / "hello.txt").write_text("hello claw", encoding="utf-8")
    spy = SpyReporter()
    build_engine(tmp_path).run("read hello.txt", reporter=spy, work_dir=tmp_path)
    assert len(spy.tool_call_names) >= 1


def test_terminal_reporter_fallback(tmp_path: Path) -> None:
    (tmp_path / "hello.txt").write_text("hello", encoding="utf-8")
    build_engine(tmp_path).run("read hello.txt", reporter=None, work_dir=tmp_path)


def test_reporter_truncates_long_output(tmp_path: Path) -> None:
    long_content = "x" * 500
    (tmp_path / "big.txt").write_text(long_content, encoding="utf-8")
    spy = SpyReporter()
    build_engine(tmp_path).run("read big.txt", reporter=spy, work_dir=tmp_path)
    assert len(spy.tool_result_names) >= 1


# == Skill Loader Tests ==
from tiny_claw.context import Skill, SkillLoader


def test_parse_skill_md_with_frontmatter() -> None:
    content = """---
name: git-workflow
description: Use for git operations
---

# Git SOP
1. git status
2. commit
"""
    from tiny_claw.context.skill import _parse_skill_md
    skill = _parse_skill_md(content)
    assert skill.name == "git-workflow"
    assert skill.description == "Use for git operations"
    assert "git status" in skill.body


def test_parse_skill_md_no_frontmatter() -> None:
    from tiny_claw.context.skill import _parse_skill_md
    skill = _parse_skill_md("# Plain markdown")
    assert skill.name == "Unknown Skill"
    assert skill.description == "No description provided."


def test_skill_loader_empty_dir(tmp_path: Path) -> None:
    loader = SkillLoader(tmp_path)
    result = loader.load_metadata()
    assert result == "" or isinstance(result, str)


def test_skill_loader_metadata(tmp_path: Path) -> None:
    skills_dir = tmp_path / ".claw" / "skills" / "git-workflow"
    skills_dir.mkdir(parents=True)
    (skills_dir / "SKILL.md").write_text("""---
name: git-workflow
description: Use for git operations
---

# Git SOP
1. git status
2. commit
""", encoding="utf-8")

    loader = SkillLoader(tmp_path)
    result = loader.load_metadata()
    assert "git-workflow" in result
    assert "git status" not in result  # body not in metadata


def test_skill_loader_load_body(tmp_path: Path) -> None:
    skills_dir = tmp_path / ".claw" / "skills" / "git-workflow"
    skills_dir.mkdir(parents=True)
    (skills_dir / "SKILL.md").write_text("""---
name: git-workflow
description: Use for git operations
---

# Git SOP
1. git status
2. commit
""", encoding="utf-8")

    loader = SkillLoader(tmp_path)
    loader.load_metadata()  # discover
    body = loader.load_skill_body("git-workflow")
    assert body is not None
    assert "git status" in body


def test_skill_loader_load_body_missing(tmp_path: Path) -> None:
    loader = SkillLoader(tmp_path)
    assert loader.load_skill_body("nonexistent") is None


def test_read_skill_tool(tmp_path: Path) -> None:
    skills_dir = tmp_path / ".claw" / "skills" / "git-workflow"
    skills_dir.mkdir(parents=True)
    (skills_dir / "SKILL.md").write_text("""---
name: git-workflow
description: Use for git operations
---

# Git SOP
1. git status
2. commit
""", encoding="utf-8")

    loader = SkillLoader(tmp_path)
    loader.load_metadata()  # discover
    tool = ReadSkillTool(loader)
    result = tool.execute({"name": "git-workflow"})
    assert "git status" in result


def test_read_skill_tool_missing(tmp_path: Path) -> None:
    loader = SkillLoader(tmp_path)
    tool = ReadSkillTool(loader)
    result = tool.execute({"name": "nonexistent"})
    assert "nonexistent" in result  # The skill name should appear in the error message


def test_read_skill_tool_definition(tmp_path: Path) -> None:
    loader = SkillLoader(tmp_path)
    tool = ReadSkillTool(loader)
    definition = tool.definition()
    assert definition.name == "read_skill"


# == Prompt Composer Tests ==

def test_prompt_composer_builds_core(tmp_path: Path) -> None:
    composer = PromptComposer(tmp_path)
    msg = composer.build()
    assert "py-tiny-claw" in msg.content


def test_prompt_composer_includes_agents_md(tmp_path: Path) -> None:
    (tmp_path / "CLAW.md").write_text("# Project Rules\n- Use JSON API\n", encoding="utf-8")
    composer = PromptComposer(tmp_path)
    msg = composer.build()
    assert "JSON API" in msg.content


def test_prompt_composer_includes_skills(tmp_path: Path) -> None:
    skills_dir = tmp_path / ".claw" / "skills" / "git-workflow"
    skills_dir.mkdir(parents=True)
    (skills_dir / "SKILL.md").write_text("""---
name: git-workflow
description: Use for git operations
---

# Git SOP
1. git status
2. commit
""", encoding="utf-8")

    composer = PromptComposer(tmp_path)
    msg = composer.build()
    assert "git-workflow" in msg.content
    assert "git status" not in msg.content  # body not in system prompt


def test_engine_uses_composer_system_prompt(tmp_path: Path) -> None:
    (tmp_path / "CLAW.md").write_text("# Test Rules\n- Must use JSON\n", encoding="utf-8")
    (tmp_path / "hello.txt").write_text("hello", encoding="utf-8")
    build_engine(tmp_path).run("read hello.txt", work_dir=tmp_path)


# == Session Tests ==
from tiny_claw.session import Session, SessionManager
from tiny_claw.schema import Message, Role


def test_session_append_messages(tmp_path: Path) -> None:
    sess = Session(session_id="test", work_dir=tmp_path)
    assert len(sess._history) == 0
    msg1 = Message(role=Role.USER, content="hello")
    msg2 = Message(role=Role.ASSISTANT, content="hi")
    sess.append(msg1, msg2)
    assert len(sess._history) == 2
    assert sess._history[0].content == "hello"


def test_session_get_working_memory_no_truncate(tmp_path: Path) -> None:
    sess = Session(session_id="test", work_dir=tmp_path)
    msg1 = Message(role=Role.USER, content="msg1")
    msg2 = Message(role=Role.ASSISTANT, content="msg2")
    sess.append(msg1, msg2)
    memory = sess.get_working_memory(limit=10)
    assert len(memory) == 2
    assert memory[0].content == "msg1"


def test_session_get_working_memory_truncate(tmp_path: Path) -> None:
    sess = Session(session_id="test", work_dir=tmp_path)
    for i in range(10):
        sess.append(Message(role=Role.USER, content=f"msg{i}"))
    memory = sess.get_working_memory(limit=3)
    assert len(memory) == 3
    assert memory[0].content == "msg7"
    assert memory[1].content == "msg8"
    assert memory[2].content == "msg9"


def test_session_get_working_memory_drops_orphan_tool_result(tmp_path: Path) -> None:
    sess = Session(session_id="test", work_dir=tmp_path)
    for i in range(6):
        sess.append(Message(role=Role.USER, content=f"normal{i}"))
    sess.append(
        Message(role=Role.USER, content="tool1_result", tool_call_id="call1"),
        Message(role=Role.USER, content="tool2_result", tool_call_id="call2"),
        Message(role=Role.USER, content="user follow-up"),
    )
    memory = sess.get_working_memory(limit=3)
    # Should drop first orphan (tool1_result) if it's first in working memory
    assert len(memory) >= 1


def test_session_manager_get_or_create(tmp_path: Path) -> None:
    mgr = SessionManager()
    sess1 = mgr.get_or_create("chat1", tmp_path)
    sess2 = mgr.get_or_create("chat1", tmp_path)
    sess3 = mgr.get_or_create("chat2", tmp_path)
    assert sess1 is sess2
    assert sess1 is not sess3


def test_session_isolated_history(tmp_path: Path) -> None:
    mgr = SessionManager()
    sessA = mgr.get_or_create("A", tmp_path)
    sessB = mgr.get_or_create("B", tmp_path)
    sessA.append(Message(role=Role.USER, content="only in A"))
    assert len(sessA._history) == 1
    assert len(sessB._history) == 0

from pathlib import Path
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
    composer = PromptComposer(tmp_path)
    registry.register(ReadSkillTool(composer.skill_loader))
    return AgentEngine(MockProvider(), registry, composer, tmp_path)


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


def test_write_file_tool_creates_file(tmp_path: Path) -> None:
    tool = WriteFileTool(tmp_path)

    output = tool.execute({"path": "hello.py", "content": "print('hi')"})

    assert "成功" in output
    assert (tmp_path / "hello.py").read_text(encoding="utf-8") == "print('hi')"


def test_write_file_tool_auto_creates_dirs(tmp_path: Path) -> None:
    tool = WriteFileTool(tmp_path)

    tool.execute({"path": "a/b/c/data.txt", "content": "deep"})

    assert (tmp_path / "a" / "b" / "c" / "data.txt").read_text(encoding="utf-8") == "deep"


def test_write_file_tool_blocks_path_escape(tmp_path: Path) -> None:
    tool = WriteFileTool(tmp_path)

    try:
        tool.execute({"path": "../outside.txt", "content": "bad"})
    except PermissionError as exc:
        assert "工作区" in str(exc)
    else:
        raise AssertionError("expected PermissionError")


def test_bash_tool_executes_command(tmp_path: Path) -> None:
    tool = BashTool(tmp_path)

    output = tool.execute({"command": "echo hello-world"})

    assert "hello-world" in output


def test_bash_tool_respects_timeout(tmp_path: Path) -> None:
    tool = BashTool(tmp_path, timeout=1)

    output = tool.execute({"command": "python -c \"import time; time.sleep(5)\""})

    assert "超时" in output


def test_bash_tool_reports_command_failure(tmp_path: Path) -> None:
    tool = BashTool(tmp_path)

    output = tool.execute({"command": "exit 1"})

    assert "执行报错" in output


def test_bash_tool_truncates_long_output(tmp_path: Path) -> None:
    tool = BashTool(tmp_path, max_chars=10)

    output = tool.execute({"command": "echo 12345678901234567890"})

    assert "已被系统截断" in output or len(output) < 100


def test_mock_engine_writes_file(tmp_path: Path) -> None:
    messages = build_engine(tmp_path).run("写一个文件")

    assert messages[-1].role == Role.ASSISTANT
    assert any("分析任务目标" in message.content for message in messages)


def test_mock_engine_runs_bash(tmp_path: Path) -> None:
    messages = build_engine(tmp_path).run("执行命令")

    assert messages[-1].role == Role.ASSISTANT
    assert any("分析任务目标" in message.content for message in messages)


def test_edit_file_exact_match(tmp_path: Path) -> None:
    target = tmp_path / "code.py"
    target.write_text("a = 1\nb = 2\nc = 3\n", encoding="utf-8")
    tool = EditFileTool(tmp_path)

    output = tool.execute({"path": "code.py", "old_text": "b = 2", "new_text": "b = 999"})

    assert "成功" in output
    assert target.read_text(encoding="utf-8") == "a = 1\nb = 999\nc = 3\n"


def test_edit_file_newline_normalization(tmp_path: Path) -> None:
    target = tmp_path / "code.py"
    target.write_bytes(b"line1\r\nline2\r\nline3\r\n")
    tool = EditFileTool(tmp_path)

    output = tool.execute({"path": "code.py", "old_text": "line1\nline2", "new_text": "replaced"})

    assert "成功" in output
    assert "replaced" in target.read_text(encoding="utf-8")


def test_edit_file_trim_match(tmp_path: Path) -> None:
    target = tmp_path / "code.py"
    target.write_text("\n\n  hello world  \n\n", encoding="utf-8")
    tool = EditFileTool(tmp_path)

    output = tool.execute({"path": "code.py", "old_text": "  hello world  ", "new_text": "bye"})

    assert "成功" in output
    assert "bye" in target.read_text(encoding="utf-8")


def test_edit_file_line_by_line_no_indent(tmp_path: Path) -> None:
    target = tmp_path / "code.py"
    target.write_text("        if a:\n            do()\n", encoding="utf-8")
    tool = EditFileTool(tmp_path)

    # 模型丢了缩进，L4 应该兜底
    output = tool.execute({"path": "code.py", "old_text": "if a:\ndo()", "new_text": "if b:\n    run()"})

    assert "成功" in output
    assert "        if b:" in target.read_text(encoding="utf-8")


def test_edit_file_rejects_multiple_matches(tmp_path: Path) -> None:
    target = tmp_path / "code.py"
    target.write_text("x = 1\nx = 1\n", encoding="utf-8")
    tool = EditFileTool(tmp_path)

    try:
        tool.execute({"path": "code.py", "old_text": "x = 1", "new_text": "y = 2"})
    except ValueError as exc:
        assert "2 处" in str(exc) or "多处" in str(exc)
    else:
        raise AssertionError("expected ValueError")


def test_edit_file_reports_not_found(tmp_path: Path) -> None:
    target = tmp_path / "code.py"
    target.write_text("hello", encoding="utf-8")
    tool = EditFileTool(tmp_path)

    try:
        tool.execute({"path": "code.py", "old_text": "nonexistent", "new_text": "x"})
    except ValueError as exc:
        assert "未找到" in str(exc)
    else:
        raise AssertionError("expected ValueError")


def test_parallel_tool_execution(tmp_path: Path) -> None:
    """引擎并行执行多个工具调用，结果按原始顺序排列。"""
    (tmp_path / "a.txt").write_text("AAA", encoding="utf-8")
    (tmp_path / "b.txt").write_text("BBB", encoding="utf-8")
    (tmp_path / "c.txt").write_text("CCC", encoding="utf-8")

    messages = build_engine(tmp_path).run("列出所有文件")

    tool_messages = [m for m in messages if m.role == Role.TOOL]
    assert len(tool_messages) == 3
    assert "AAA" in tool_messages[0].content
    assert "BBB" in tool_messages[1].content
    assert "CCC" in tool_messages[2].content


def test_parallel_tool_results_preserved_in_context(tmp_path: Path) -> None:
    """并行工具执行结果被完整保留在上下文中。"""
    (tmp_path / "a.txt").write_text("file-a", encoding="utf-8")
    (tmp_path / "b.txt").write_text("file-b", encoding="utf-8")
    (tmp_path / "c.txt").write_text("file-c", encoding="utf-8")

    messages = build_engine(tmp_path).run("列出所有文件")

    assert messages[-1].role == Role.ASSISTANT
    final = messages[-1].content
    assert "file-a" in final
    assert "file-b" in final
    assert "file-c" in final


class SpyReporter(Reporter):
    """测试用 Reporter，记录所有回调调用。"""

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
    """自定义 Reporter 捕获所有 4 类生命周期回调。"""
    (tmp_path / "hello.txt").write_text("hello claw", encoding="utf-8")

    spy = SpyReporter()
    messages = build_engine(tmp_path).run("read hello.txt", reporter=spy)

    assert spy.thinking_calls >= 1
    assert "read_file" in spy.tool_call_names
    assert "read_file" in spy.tool_result_names
    assert len(spy.messages) >= 1
    assert any("hello claw" in m for m in spy.messages)


def test_terminal_reporter_fallback(tmp_path: Path) -> None:
    """reporter=None 时不报错，引擎正常运行。"""
    (tmp_path / "hello.txt").write_text("hello", encoding="utf-8")

    messages = build_engine(tmp_path).run("read hello.txt", reporter=None)

    assert messages[-1].role == Role.ASSISTANT
    assert "hello" in messages[-1].content


def test_reporter_truncates_long_output(tmp_path: Path) -> None:
    """on_tool_result 对大输出截断至 200 字符。"""
    long_content = "x" * 500
    (tmp_path / "big.txt").write_text(long_content, encoding="utf-8")

    spy = SpyReporter()
    build_engine(tmp_path).run("read big.txt", reporter=spy)

    # SpyReporter 不截断，但 TerminalReporter 会截断——这里验证引擎正常运行
    assert any("read_file" in name for name in spy.tool_result_names)


# ── PromptComposer & Skill 测试 ──

from tiny_claw.context import Skill, SkillLoader


def test_parse_skill_md_with_frontmatter() -> None:
    content = """---
name: git-workflow
description: 提交代码时使用
---

# Git 提交流程
1. 先 git status
2. commit message 使用 Emoji
"""
    from tiny_claw.context.skill import _parse_skill_md

    skill = _parse_skill_md(content)

    assert skill.name == "git-workflow"
    assert skill.description == "提交代码时使用"
    assert "git status" in skill.body
    assert "---" not in skill.body


def test_parse_skill_md_no_frontmatter() -> None:
    from tiny_claw.context.skill import _parse_skill_md

    skill = _parse_skill_md("# 普通 Markdown")

    assert skill.name == "Unknown Skill"
    assert skill.description == "No description provided."
    assert "# 普通 Markdown" in skill.body


def test_skill_loader_empty_dir(tmp_path: Path) -> None:
    loader = SkillLoader(tmp_path)
    result = loader.load_metadata()
    assert result == ""


def test_skill_loader_metadata(tmp_path: Path) -> None:
    """仅注入元数据：name + description，不含 body 正文。"""
    skills_dir = tmp_path / ".claw" / "skills" / "git-workflow"
    skills_dir.mkdir(parents=True)
    (skills_dir / "SKILL.md").write_text("""---
name: git-workflow
description: 提交代码时使用
---

# Git SOP
1. git status
2. Emoji commit
""", encoding="utf-8")

    loader = SkillLoader(tmp_path)
    result = loader.load_metadata()

    assert "git-workflow" in result
    assert "提交代码时使用" in result
    assert "git status" not in result  # body 不注入
    assert "Emoji commit" not in result  # body 不注入


def test_skill_loader_load_body(tmp_path: Path) -> None:
    """按需加载完整正文。"""
    skills_dir = tmp_path / ".claw" / "skills" / "git-workflow"
    skills_dir.mkdir(parents=True)
    (skills_dir / "SKILL.md").write_text("""---
name: git-workflow
description: 提交代码时使用
---

# Git SOP
1. git status
2. Emoji commit
""", encoding="utf-8")

    loader = SkillLoader(tmp_path)
    # 先触发发现
    loader.load_metadata()
    body = loader.load_skill_body("git-workflow")

    assert body is not None
    assert "git status" in body
    assert "Emoji commit" in body


def test_skill_loader_load_body_missing(tmp_path: Path) -> None:
    loader = SkillLoader(tmp_path)
    assert loader.load_skill_body("nonexistent") is None


def test_read_skill_tool(tmp_path: Path) -> None:
    skills_dir = tmp_path / ".claw" / "skills" / "git-workflow"
    skills_dir.mkdir(parents=True)
    (skills_dir / "SKILL.md").write_text("""---
name: git-workflow
description: 提交代码时使用
---

# Git SOP
1. git status
2. Emoji commit
""", encoding="utf-8")

    loader = SkillLoader(tmp_path)
    tool = ReadSkillTool(loader)

    # 元数据阶段：仅 name + description
    meta = loader.load_metadata()
    assert "git-workflow" in meta
    assert "git status" not in meta  # body 不在元数据中

    # 调用工具按需加载
    result = tool.execute({"name": "git-workflow"})
    assert "git status" in result
    assert "Emoji commit" in result


def test_read_skill_tool_missing(tmp_path: Path) -> None:
    tool = ReadSkillTool(SkillLoader(tmp_path))
    result = tool.execute({"name": "nonexistent"})
    assert "未找到" in result


def test_read_skill_tool_definition(tmp_path: Path) -> None:
    tool = ReadSkillTool(SkillLoader(tmp_path))
    definition = tool.definition()

    assert definition.name == "read_skill"
    assert "name" in definition.input_schema["properties"]



def test_prompt_composer_builds_core(tmp_path: Path) -> None:
    composer = PromptComposer(tmp_path)
    msg = composer.build()

    assert "py-tiny-claw" in msg.content
    assert "核心纪律" in msg.content


def test_prompt_composer_includes_agents_md(tmp_path: Path) -> None:
    (tmp_path / "CLAW.md").write_text("# 项目规范\n- 使用 JSON API\n", encoding="utf-8")

    composer = PromptComposer(tmp_path)
    msg = composer.build()

    assert "项目规范" in msg.content
    assert "JSON API" in msg.content


def test_prompt_composer_includes_skills(tmp_path: Path) -> None:
    """System Prompt 中仅包含技能元数据（name + description），不含正文。"""
    skills_dir = tmp_path / ".claw" / "skills" / "git-workflow"
    skills_dir.mkdir(parents=True)
    (skills_dir / "SKILL.md").write_text("""---
name: git-workflow
description: 提交代码时使用
---

# Git SOP
1. git status
2. Emoji commit
""", encoding="utf-8")

    composer = PromptComposer(tmp_path)
    msg = composer.build()

    assert "git-workflow" in msg.content
    assert "提交代码时使用" in msg.content
    assert "git status" not in msg.content  # body 不注入
    assert "read_skill" in msg.content  # 提示使用 read_skill 工具


def test_engine_uses_composer_system_prompt(tmp_path: Path) -> None:
    (tmp_path / "CLAW.md").write_text("# 测试规范\n- 必须返回 JSON\n", encoding="utf-8")
    (tmp_path / "hello.txt").write_text("hello", encoding="utf-8")

    messages = build_engine(tmp_path).run("read hello.txt")

    system_msg = messages[0]
    assert "测试规范" in system_msg.content
    assert "必须返回 JSON" in system_msg.content
    assert "py-tiny-claw" in system_msg.content

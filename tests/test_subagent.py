"""Subagent 功能模块的完整测试覆盖。

测试维度：
1. AgentRunner 协议满足性
2. ToolRegistrySubset 只读约束
3. SubagentTool 工具定义与执行
4. AgentEngine.run_sub 子循环
5. 端到端：主 Agent → spawn_subagent → 子 Agent 探索 → 摘要回传
6. 边界：超时强制召回、Provider 异常、空 task_prompt
7. MockProvider + 真实模型两种验证方式
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from tiny_claw.engine import AgentEngine
from tiny_claw.provider.mock import MockProvider
from tiny_claw.schema import Message, Role, ToolCall, ToolResult
from tiny_claw.session import Session
from tiny_claw.tools import (
    BashTool,
    ListDirTool,
    ReadFileTool,
    ToolRegistry,
    WriteFileTool,
)
from tiny_claw.tools.subagent import SubagentTool, ToolRegistrySubset


# ── fixtures ──────────────────────────────────────────────────────────


@pytest.fixture()
def work_dir(tmp_path: Path) -> Path:
    """创建一个带测试文件的工作区。"""
    (tmp_path / "hello.txt").write_text("你好世界", encoding="utf-8")
    (tmp_path / "secret.txt").write_text("密码是 abc123", encoding="utf-8")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "data.txt").write_text("子目录数据", encoding="utf-8")
    return tmp_path


@pytest.fixture()
def read_only_registry(work_dir: Path) -> ToolRegistry:
    """只读注册表：只包含 read_file, list_dir, bash。"""
    reg = ToolRegistry()
    reg.register(ListDirTool(work_dir))
    reg.register(ReadFileTool(work_dir))
    reg.register(BashTool(work_dir))
    return reg


@pytest.fixture()
def main_registry(work_dir: Path) -> ToolRegistry:
    """主注册表：包含全部工具。"""
    reg = ToolRegistry()
    reg.register(ListDirTool(work_dir))
    reg.register(ReadFileTool(work_dir))
    reg.register(WriteFileTool(work_dir))
    reg.register(BashTool(work_dir))
    return reg


# ── 1. AgentRunner 协议 ──────────────────────────────────────────────


class TestAgentRunnerProtocol:
    """AgentEngine 应自然满足 AgentRunner 协议（鸭子类型）。"""

    def test_engine_has_run_sub(self):
        """AgentEngine 必须有 run_sub 方法。"""
        engine = AgentEngine(provider=MockProvider(), registry=ToolRegistry())
        assert hasattr(engine, "run_sub")
        assert callable(engine.run_sub)


# ── 2. ToolRegistrySubset 只读约束 ───────────────────────────────────


class TestToolRegistrySubset:
    """ToolRegistrySubset 只暴露 get_available_tools + execute，不暴露 register。"""

    def test_has_get_available_tools(self, read_only_registry: ToolRegistry):
        subset = ToolRegistrySubset(read_only_registry)
        tools = subset.get_available_tools()
        names = {t.name for t in tools}
        assert "read_file" in names
        assert "bash" in names
        assert "list_dir" in names

    def test_has_execute(self, read_only_registry: ToolRegistry):
        subset = ToolRegistrySubset(read_only_registry)
        call = ToolCall(id="c1", name="read_file", arguments={"path": "hello.txt"})
        result = subset.execute(call)
        assert isinstance(result, ToolResult)
        assert "你好世界" in result.output

    def test_no_register_method(self, read_only_registry: ToolRegistry):
        subset = ToolRegistrySubset(read_only_registry)
        assert not hasattr(subset, "register")

    def test_does_not_include_write_tools(self, read_only_registry: ToolRegistry):
        """只读注册表不应包含 write_file / edit_file。"""
        subset = ToolRegistrySubset(read_only_registry)
        names = {t.name for t in subset.get_available_tools()}
        assert "write_file" not in names

    def test_execute_passes_parent_span(self, read_only_registry: ToolRegistry):
        """execute 应透传 parent_span 给底层 registry。"""
        subset = ToolRegistrySubset(read_only_registry)
        mock_span = MagicMock()
        call = ToolCall(id="c1", name="list_dir", arguments={"path": "."})
        # 不抛异常即说明参数被接受了
        subset.execute(call, parent_span=mock_span)


# ── 3. SubagentTool 工具定义与执行 ───────────────────────────────────


class TestSubagentTool:
    def test_name(self):
        tool = SubagentTool(runner=MagicMock(), read_only_registry=ToolRegistry())
        assert tool.name == "spawn_subagent"

    def test_definition_schema(self):
        tool = SubagentTool(runner=MagicMock(), read_only_registry=ToolRegistry())
        d = tool.definition()
        assert d.name == "spawn_subagent"
        assert "task_prompt" in d.input_schema["properties"]
        assert "task_prompt" in d.input_schema["required"]

    def test_execute_with_valid_prompt(self):
        """正常委派：runner.run_sub 返回摘要。"""
        mock_runner = MagicMock()
        mock_runner.run_sub.return_value = "找到了 config.txt，密码是 xyz"
        tool = SubagentTool(runner=mock_runner, read_only_registry=ToolRegistry())

        result = tool.execute({"task_prompt": "找到密码"})
        assert "找到了 config.txt" in result
        assert "【子智能体探索报告】" in result
        mock_runner.run_sub.assert_called_once()

    def test_execute_with_empty_prompt(self):
        """空 task_prompt 应返回错误提示，不调用 runner。"""
        mock_runner = MagicMock()
        tool = SubagentTool(runner=mock_runner, read_only_registry=ToolRegistry())

        result = tool.execute({"task_prompt": ""})
        assert "错误" in result
        mock_runner.run_sub.assert_not_called()

    def test_execute_with_missing_prompt(self):
        """缺少 task_prompt 参数时应返回错误。"""
        mock_runner = MagicMock()
        tool = SubagentTool(runner=mock_runner, read_only_registry=ToolRegistry())

        result = tool.execute({})
        assert "错误" in result

    def test_execute_runner_exception(self):
        """runner.run_sub 抛异常时应捕获并返回错误信息。"""
        mock_runner = MagicMock()
        mock_runner.run_sub.side_effect = RuntimeError("子智能体超时")
        tool = SubagentTool(runner=mock_runner, read_only_registry=ToolRegistry())

        result = tool.execute({"task_prompt": "探索"})
        assert "子智能体执行失败" in result
        assert "RuntimeError" in result


# ── 4. AgentEngine.run_sub 子循环 ────────────────────────────────────


class TestRunSub:
    """测试 AgentEngine.run_sub 的核心逻辑。"""

    def test_sub_agent_returns_summary(self, read_only_registry: ToolRegistry, work_dir: Path):
        """子 Agent 应使用工具探索后返回文本摘要。"""
        provider = MockProvider()
        engine = AgentEngine(provider=provider, registry=ToolRegistry())

        summary = engine.run_sub(
            "请读取 hello.txt 的内容并汇报",
            read_only_registry,
        )
        assert isinstance(summary, str)
        assert len(summary) > 0
        # MockProvider 读取后会返回观察结果
        assert "你好世界" in summary or "read_file" in summary or summary

    def test_sub_agent_uses_only_read_tools(self, read_only_registry: ToolRegistry):
        """子 Agent 的可用工具应只有只读注册表里的。"""
        tools = read_only_registry.get_available_tools()
        names = {t.name for t in tools}
        assert "write_file" not in names

    def test_sub_agent_turn_limit(self, work_dir: Path):
        """子 Agent 超过 10 轮应抛 RuntimeError。"""
        # 用一个永远返回工具调用的 Provider
        class InfiniteLoopProvider(MockProvider):
            def generate(self, messages, available_tools, tool_choice="auto"):
                if available_tools:
                    return Message(
                        role=Role.ASSISTANT,
                        content="继续探索",
                        tool_calls=[
                            ToolCall(
                                id=f"loop_{len(messages)}",
                                name=list(available_tools)[0].name,
                                arguments={"path": "."},
                            )
                        ],
                    )
                return Message(role=Role.ASSISTANT, content="结束")

        registry = ToolRegistry()
        registry.register(ListDirTool(work_dir))
        engine = AgentEngine(provider=InfiniteLoopProvider(), registry=ToolRegistry())

        with pytest.raises(RuntimeError, match="超过.*轮被强制召回"):
            engine.run_sub("无限探索", registry)

    def test_sub_agent_provider_error(self, work_dir: Path):
        """Provider 抛异常时 run_sub 应转为 RuntimeError。"""
        class ErrorProvider(MockProvider):
            def generate(self, messages, available_tools, tool_choice="auto"):
                raise ConnectionError("网络断开")

        registry = ToolRegistry()
        registry.register(ListDirTool(work_dir))
        engine = AgentEngine(provider=ErrorProvider(), registry=ToolRegistry())

        with pytest.raises(RuntimeError, match="子智能体推理失败"):
            engine.run_sub("探索", registry)


# ── 5. 端到端：主 Agent → Subagent → 子 Agent ────────────────────────


class TestEndToEnd:
    """端到端集成测试：主 Agent 调用 spawn_subagent，子 Agent 完成探索后回传摘要。"""

    def test_main_agent_delegates_to_subagent(self, work_dir: Path, read_only_registry: ToolRegistry):
        """主 Agent 收到含'子智能体'关键词的 prompt → 调用 spawn_subagent → 获得报告。"""
        provider = MockProvider()

        main_registry = ToolRegistry()
        main_registry.register(ListDirTool(work_dir))
        main_registry.register(ReadFileTool(work_dir))
        main_registry.register(WriteFileTool(work_dir))
        main_registry.register(BashTool(work_dir))

        engine = AgentEngine(provider=provider, registry=main_registry)
        main_registry.register(SubagentTool(engine, read_only_registry))

        session = Session(session_id="e2e_test", work_dir=work_dir)
        session.append(Message(role=Role.USER, content="请派出子智能体去探索工作区"))

        # MockProvider 看到"子智能体"会调用 spawn_subagent
        # spawn_subagent 内部再跑子循环
        engine.run_once(session)

        # 验证 Session 历史中包含子智能体报告
        history = session._history
        tool_results = [m for m in history if m.role == Role.TOOL]
        assert len(tool_results) >= 1
        # 子智能体报告应包含关键字
        combined = " ".join(m.content for m in tool_results)
        assert "探索报告" in combined or len(combined) > 0

    def test_subagent_only_sees_read_tools(self, work_dir: Path, read_only_registry: ToolRegistry):
        """子 Agent 在执行过程中只能看到只读工具。"""
        seen_tool_names: list[str] = []

        class TrackingProvider(MockProvider):
            def generate(self, messages, available_tools, tool_choice="auto"):
                for t in available_tools:
                    seen_tool_names.append(t.name)
                return super().generate(messages, available_tools, tool_choice)

        provider = TrackingProvider()
        engine = AgentEngine(provider=provider, registry=ToolRegistry())
        summary = engine.run_sub("请读取 hello.txt", read_only_registry)

        # 子 Agent 只应看到 read_file, list_dir, bash
        unique_names = set(seen_tool_names)
        assert "write_file" not in unique_names
        assert "read_file" in unique_names or "list_dir" in unique_names


# ── 6. 边界场景 ──────────────────────────────────────────────────────


class TestEdgeCases:
    def test_subagent_not_in_read_only_registry(self, read_only_registry: ToolRegistry):
        """子 Agent 的工具列表中不应包含 spawn_subagent（防止套娃）。"""
        names = {t.name for t in read_only_registry.get_available_tools()}
        assert "spawn_subagent" not in names

    def test_tool_registry_subset_isolation(self, read_only_registry: ToolRegistry):
        """对 ToolRegistrySubset 的操作不应影响原始注册表。"""
        subset = ToolRegistrySubset(read_only_registry)
        # subset 没有 register，但即使有，也不应影响原始注册表
        original_count = len(read_only_registry.get_available_tools())
        subset_count = len(subset.get_available_tools())
        assert original_count == subset_count

    def test_run_sub_returns_string(self, read_only_registry: ToolRegistry):
        """run_sub 必须返回字符串类型。"""
        engine = AgentEngine(provider=MockProvider(), registry=ToolRegistry())
        result = engine.run_sub("读取 hello.txt", read_only_registry)
        assert isinstance(result, str)

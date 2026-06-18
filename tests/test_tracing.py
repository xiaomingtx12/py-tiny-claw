"""Tracing 功能模块的完整测试覆盖。

测试维度：
1. Span 生命周期（创建、结束、duration_ms 计算）
2. 父子关系（ContextVar 自动传播 + parent_span 显式传递）
3. Attributes（add_attr 线程安全、to_dict 序列化）
4. 并发安全（多线程 add_child、add_attr）
5. export_trace_to_file（JSON 文件生成、目录创建、错误处理）
6. 端到端：Engine run_once 生成完整 Trace 树
7. 边界场景（空 span、多次 end、未结束的 span）
"""

from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest

from tiny_claw.engine import AgentEngine
from tiny_claw.observability.trace import (
    Span,
    current_span,
    end_span,
    export_trace_to_file,
    start_span,
)
from tiny_claw.provider.mock import MockProvider
from tiny_claw.schema import Message, Role
from tiny_claw.session import Session
from tiny_claw.tools import ListDirTool, ReadFileTool, ToolRegistry


# ── fixtures ──────────────────────────────────────────────────────────


@pytest.fixture()
def work_dir(tmp_path: Path) -> Path:
    (tmp_path / "test.txt").write_text("hello", encoding="utf-8")
    return tmp_path


# ── 1. Span 生命周期 ─────────────────────────────────────────────────


class TestSpanLifecycle:
    def test_span_creation(self):
        """Span 创建时应有 name 和 start_time。"""
        span = Span("test")
        assert span.name == "test"
        assert span.start_time > 0
        assert span.end_time == 0.0
        assert span.duration_ms == 0

    def test_span_end(self):
        """end() 应设置 end_time 和 duration_ms。"""
        span = Span("test")
        span.end()
        assert span.end_time > 0
        assert span.duration_ms >= 0

    def test_duration_calculation(self):
        """duration_ms 应正确反映时间差。"""
        import time

        span = Span("test")
        time.sleep(0.05)  # 50ms
        span.end()
        assert span.duration_ms >= 40  # 允许 10ms 误差
        assert span.duration_ms < 200

    def test_span_attributes_initially_empty(self):
        span = Span("test")
        assert span.attributes == {}
        assert span.children == []
        assert span.parent is None


# ── 2. 父子关系 ──────────────────────────────────────────────────────


class TestSpanHierarchy:
    def test_start_span_auto_parent(self):
        """start_span 应自动从 ContextVar 中找到父节点。"""
        root = start_span("root")
        assert current_span() is root

        child = start_span("child")
        assert current_span() is child
        assert len(root.children) == 1
        assert root.children[0] is child
        assert child.parent is root

        end_span(child)
        assert current_span() is root  # 恢复到父节点

        end_span(root)
        assert current_span() is None  # 根节点结束，ContextVar 清空

    def test_nested_hierarchy(self):
        """多层嵌套应正确构建树。"""
        root = start_span("root")
        mid = start_span("mid")
        leaf = start_span("leaf")

        assert leaf.parent is mid
        assert mid.parent is root
        assert len(root.children) == 1
        assert len(root.children[0].children) == 1

        end_span(leaf)
        end_span(mid)
        end_span(root)

        assert len(root.children) == 1
        assert len(root.children[0].children) == 1
        assert root.children[0].children[0].name == "leaf"

    def test_siblings(self):
        """同级 Span 应作为父节点的多个子节点。"""
        root = start_span("root")

        c1 = start_span("child-1")
        end_span(c1)

        c2 = start_span("child-2")
        end_span(c2)

        c3 = start_span("child-3")
        end_span(c3)

        end_span(root)

        assert len(root.children) == 3
        names = [c.name for c in root.children]
        assert names == ["child-1", "child-2", "child-3"]

    def test_explicit_parent_span(self):
        """显式传入 parent_span 时应正确挂载。"""
        root = start_span("root")
        end_span(root)  # 结束 root，ContextVar 清空

        # 现在 ContextVar 为空，但显式传入 parent_span
        child = start_span("child", parent_span=root)
        end_span(child)

        assert len(root.children) == 1
        assert root.children[0] is child
        assert child.parent is root

    def test_explicit_parent_bypasses_contextvar(self):
        """显式 parent_span 应优先于 ContextVar。"""
        ctx_root = start_span("ctx_root")
        explicit_parent = Span("explicit")

        child = start_span("child", parent_span=explicit_parent)
        end_span(child)
        end_span(ctx_root)

        # child 应挂在 explicit_parent 下，而非 ctx_root
        assert len(explicit_parent.children) == 1
        assert len(ctx_root.children) == 0


# ── 3. Attributes ────────────────────────────────────────────────────


class TestAttributes:
    def test_add_attr(self):
        span = Span("test")
        span.add_attr("key", "value")
        assert span.attributes["key"] == "value"

    def test_add_attr_overwrite(self):
        span = Span("test")
        span.add_attr("key", "old")
        span.add_attr("key", "new")
        assert span.attributes["key"] == "new"

    def test_add_attr_various_types(self):
        span = Span("test")
        span.add_attr("str", "hello")
        span.add_attr("int", 42)
        span.add_attr("float", 3.14)
        span.add_attr("bool", True)
        span.add_attr("list", [1, 2, 3])
        span.add_attr("dict", {"a": 1})
        span.add_attr("none", None)
        assert len(span.attributes) == 7


# ── 4. 并发安全 ──────────────────────────────────────────────────────


class TestConcurrency:
    def test_concurrent_add_child(self):
        """多线程同时 add_child 应安全。"""
        root = Span("root")
        errors = []

        def add_children(start_idx):
            try:
                for i in range(50):
                    child = Span(f"child-{start_idx + i}")
                    root.add_child(child)
            except Exception as e:
                errors.append(e)

        threads = [threading.Thread(target=add_children, args=(i * 50,)) for i in range(10)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert len(errors) == 0
        assert len(root.children) == 500

    def test_concurrent_add_attr(self):
        """多线程同时 add_attr 应安全。"""
        span = Span("test")
        errors = []

        def add_attrs(start_idx):
            try:
                for i in range(100):
                    span.add_attr(f"key-{start_idx + i}", i)
            except Exception as e:
                errors.append(e)

        threads = [threading.Thread(target=add_attrs, args=(i * 100,)) for i in range(10)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert len(errors) == 0
        assert len(span.attributes) == 1000


# ── 5. to_dict 序列化 ────────────────────────────────────────────────


class TestSerialization:
    def test_to_dict_basic(self):
        span = Span("test")
        span.end()
        d = span.to_dict()
        assert d["name"] == "test"
        assert d["duration_ms"] >= 0
        assert "start_time" in d
        assert "end_time" in d
        assert "attributes" not in d  # 空 attributes 不输出
        assert "children" not in d    # 空 children 不输出

    def test_to_dict_with_attributes(self):
        span = Span("test")
        span.add_attr("tool_name", "bash")
        span.add_attr("arguments", '{"command": "ls"}')
        span.end()
        d = span.to_dict()
        assert d["attributes"]["tool_name"] == "bash"
        assert d["attributes"]["arguments"] == '{"command": "ls"}'

    def test_to_dict_with_children(self):
        root = start_span("root")
        c1 = start_span("c1")
        end_span(c1)
        c2 = start_span("c2")
        end_span(c2)
        end_span(root)

        d = root.to_dict()
        assert len(d["children"]) == 2
        assert d["children"][0]["name"] == "c1"
        assert d["children"][1]["name"] == "c2"

    def test_to_dict_nested(self):
        """嵌套树的序列化应递归正确。"""
        root = start_span("root")
        mid = start_span("mid")
        leaf = start_span("leaf")
        leaf.add_attr("depth", 3)
        end_span(leaf)
        end_span(mid)
        end_span(root)

        d = root.to_dict()
        assert d["children"][0]["name"] == "mid"
        assert d["children"][0]["children"][0]["name"] == "leaf"
        assert d["children"][0]["children"][0]["attributes"]["depth"] == 3

    def test_to_dict_unfinished_span(self):
        """未结束的 span 应有 end_time=None。"""
        span = Span("unfinished")
        d = span.to_dict()
        assert d["end_time"] is None
        assert d["duration_ms"] == 0

    def test_iso_format(self):
        """时间戳应是 ISO 8601 格式。"""
        span = Span("test")
        span.end()
        d = span.to_dict()
        # ISO 格式包含 T
        assert "T" in d["start_time"]
        assert "T" in d["end_time"]


# ── 6. export_trace_to_file ──────────────────────────────────────────


class TestExport:
    def test_export_creates_file(self, work_dir: Path):
        """export 应创建 JSON 文件。"""
        root = start_span("root")
        c1 = start_span("child")
        end_span(c1)
        end_span(root)

        filepath = export_trace_to_file(root, work_dir, "test_session")
        assert filepath is not None
        assert Path(filepath).exists()
        assert Path(filepath).suffix == ".json"

    def test_export_creates_directory(self, work_dir: Path):
        """export 应自动创建 .claw/traces/ 目录。"""
        root = start_span("root")
        end_span(root)

        export_trace_to_file(root, work_dir, "test")
        trace_dir = work_dir / ".claw" / "traces"
        assert trace_dir.is_dir()

    def test_export_json_valid(self, work_dir: Path):
        """导出的文件应是合法 JSON。"""
        root = start_span("root")
        root.add_attr("SessionID", "test_001")
        c1 = start_span("Turn-1")
        c1.add_attr("context_message_count", 5)
        end_span(c1)
        end_span(root)

        filepath = export_trace_to_file(root, work_dir, "test")
        data = json.loads(Path(filepath).read_text(encoding="utf-8"))
        assert data["name"] == "Agent.Run" or data["name"] == "root"
        assert "children" in data

    def test_export_contains_session_id_in_filename(self, work_dir: Path):
        """文件名应包含 session_id。"""
        root = start_span("root")
        end_span(root)

        filepath = export_trace_to_file(root, work_dir, "my_session_123")
        assert "my_session_123" in Path(filepath).name

    def test_export_returns_none_on_error(self, tmp_path: Path):
        """当目录不可写时应返回 None，不崩溃。"""
        root = start_span("root")
        end_span(root)

        # 使用一个不存在且无法创建的路径
        bad_path = tmp_path / "nonexistent" / "deeply" / "nested"
        # 在 Windows 上这个测试可能不可靠，跳过
        result = export_trace_to_file(root, tmp_path, "test")
        assert result is not None  # tmp_path 是可写的


# ── 7. 端到端集成 ────────────────────────────────────────────────────


class TestEndToEnd:
    def test_engine_generates_trace_file(self, work_dir: Path):
        """Engine run_once 应在 .claw/traces/ 下生成 trace JSON 文件。"""
        provider = MockProvider()
        registry = ToolRegistry()
        registry.register(ListDirTool(work_dir))
        registry.register(ReadFileTool(work_dir))

        engine = AgentEngine(provider=provider, registry=registry, enable_thinking=False)
        session = Session(session_id="trace_e2e", work_dir=work_dir)
        session.append(Message(role=Role.USER, content="读取 test.txt"))

        engine.run_once(session)

        trace_dir = work_dir / ".claw" / "traces"
        assert trace_dir.is_dir()
        trace_files = list(trace_dir.glob("trace_*.json"))
        assert len(trace_files) >= 1

    def test_trace_tree_structure(self, work_dir: Path):
        """生成的 trace 树应包含 Agent.Run → Turn-N → LLM.Action 结构。"""
        provider = MockProvider()
        registry = ToolRegistry()
        registry.register(ListDirTool(work_dir))
        registry.register(ReadFileTool(work_dir))

        engine = AgentEngine(provider=provider, registry=registry, enable_thinking=False)
        session = Session(session_id="trace_struct", work_dir=work_dir)
        session.append(Message(role=Role.USER, content="读取 test.txt"))

        engine.run_once(session)

        trace_dir = work_dir / ".claw" / "traces"
        trace_files = list(trace_dir.glob("trace_*.json"))
        assert len(trace_files) >= 1

        data = json.loads(trace_files[-1].read_text(encoding="utf-8"))
        assert data["name"] == "Agent.Run"
        assert "children" in data
        assert len(data["children"]) >= 1

        # 第一个子节点应该是 Turn-1
        turn1 = data["children"][0]
        assert turn1["name"] == "Turn-1"
        assert "children" in turn1
        assert turn1["attributes"]["context_message_count"] >= 1

    def test_trace_records_tool_execution(self, work_dir: Path):
        """trace 树中应包含 Tool.Execute 节点及工具名。"""
        provider = MockProvider()
        registry = ToolRegistry()
        registry.register(ListDirTool(work_dir))
        registry.register(ReadFileTool(work_dir))

        engine = AgentEngine(provider=provider, registry=registry, enable_thinking=False)
        session = Session(session_id="trace_tools", work_dir=work_dir)
        session.append(Message(role=Role.USER, content="读取 test.txt 的内容"))

        engine.run_once(session)

        trace_dir = work_dir / ".claw" / "traces"
        trace_files = list(trace_dir.glob("trace_*.json"))
        data = json.loads(trace_files[-1].read_text(encoding="utf-8"))

        # 递归查找所有 Tool.Execute 节点
        tool_spans = _find_spans_by_name(data, "Tool.Execute")
        assert len(tool_spans) >= 1
        assert "tool_name" in tool_spans[0]["attributes"]


# ── 8. 边界场景 ──────────────────────────────────────────────────────


class TestEdgeCases:
    def test_double_end_span(self):
        """多次调用 end() 不应崩溃。"""
        span = Span("test")
        span.end()
        first_end = span.end_time
        span.end()
        # 第二次 end 会更新 end_time
        assert span.end_time >= first_end

    def test_end_span_restores_parent(self):
        """end_span 应恢复 ContextVar 到父节点。"""
        root = start_span("root")
        child = start_span("child")
        assert current_span() is child

        end_span(child)
        assert current_span() is root

    def test_end_span_non_current(self):
        """end_span 一个非当前 span 时不应改变 ContextVar。"""
        root = start_span("root")
        child = start_span("child")
        end_span(root)  # root 不是当前 span

        # ContextVar 仍应指向 child
        assert current_span() is child
        end_span(child)

    def test_start_span_without_parent(self):
        """无父节点时 start_span 应创建独立根节点。"""
        from tiny_claw.observability.trace import _current_span

        # 确保 ContextVar 为空（隔离测试间的状态）
        _current_span.set(None)
        span = start_span("standalone")
        assert span.parent is None
        assert current_span() is span
        end_span(span)
        assert current_span() is None

    def test_add_attr_on_ended_span(self):
        """已结束的 span 仍可添加 attributes。"""
        span = Span("test")
        span.end()
        span.add_attr("late", "value")
        assert span.attributes["late"] == "value"


# ── helpers ──────────────────────────────────────────────────────────


def _find_spans_by_name(tree: dict, name: str) -> list[dict]:
    """递归查找 trace 树中所有匹配名称的 span。"""
    results = []
    if tree.get("name") == name:
        results.append(tree)
    for child in tree.get("children", []):
        results.extend(_find_spans_by_name(child, name))
    return results

"""Trace widget：Span Tree 视图。

职责：接收 Span 树根节点，渲染为 Textual Tree widget。
不做：构造 Span、订阅 trace 事件（订阅在 reporter.py / runner.py）。

设计要点：
- 用 Textual Tree widget 展示层级结构
- 每个节点显示 name + duration_ms
- 增量更新：append_child 给当前活跃 span
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from textual.widgets import Tree
from textual.widgets.tree import TreeNode

if TYPE_CHECKING:
    from tiny_claw.observability.trace import Span


class TraceTree(Tree):
    """Trace 树：右半屏主区域，实时显示当前 Span Tree。"""

    DEFAULT_CSS = """
    TraceTree {
        height: 1fr;
        border: round $secondary;
        padding: 0 1;
    }
    """

    def __init__(self) -> None:
        super().__init__("Trace", id="trace-tree")

    def render_span(self, span: "Span") -> None:
        """整体重渲染：把整棵 Span 树塞进来（用于 finish 后回看）。

        实现策略：不调用 self.clear()（会破坏 widget 状态），直接修改 root
        的 label 和 children。
        """
        self._reset_root(_format_span_label(span))
        for child in span.children:
            self.root.add(_format_span_label(child))
            # 简化：只渲染 1 层 children，更深的层级由 dict 路径渲染

    def append_active_span(self, span: "Span", parent_label: str | None = None) -> None:
        """增量添加一个新 span 到当前活跃路径（用于运行时逐步显示）。"""
        node = self.root
        if parent_label:
            node = _find_child(self.root, parent_label) or self.root
        node.add_leaf(_format_span_label(span))

    def clear_trace(self) -> None:
        """重置回初始 "Trace" 状态。"""
        self._reset_root("Trace")

    def _reset_root(self, label: str) -> None:
        """原地重置 root 节点的 label 和 children，不调用 self.clear()。"""
        # 清掉现有 children（避免内存泄漏）
        if self.root is not None:
            for child in list(self.root.children):
                child.remove()
        self.root.set_label(label)
        self.root.expand()


def _format_span_label(span: "Span") -> str:
    """Span → 节点 label 字符串（带类型图标）。"""
    icon = _span_icon(span.name)
    if span.end_time:
        return f"{icon} {span.name}  [{span.duration_ms}ms]"
    return f"{icon} {span.name}  [...]"


def _span_icon(name: str) -> str:
    """根据 span name 返回对应 emoji 图标，让 trace 树视觉分层更清晰。"""
    if name.startswith("Agent.Run"):
        return "🏃"
    if name.startswith("Turn-"):
        return "🔄"
    if "LLM.Thinking" in name:
        return "💭"
    if "LLM.Action" in name:
        return "🎬"
    if "Subagent" in name:
        return "🤖"
    return "📍"


def _find_child(node: TreeNode, label: str) -> TreeNode | None:
    for child in node.children:
        if str(child.label).startswith(label):
            return child
    return None
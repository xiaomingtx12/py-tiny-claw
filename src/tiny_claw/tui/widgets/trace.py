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
        """整体重渲染：把整棵 Span 树塞进来（用于 finish 后回看）。"""
        self.clear()
        self.root = self.add_root(_format_span_label(span), expand=True)
        for child in span.children:
            self._add_span_node(self.root, child)

    def append_active_span(self, span: "Span", parent_label: str | None = None) -> None:
        """增量添加一个新 span 到当前活跃路径（用于运行时逐步显示）。"""
        node = self.root
        if parent_label:
            node = _find_child(self.root, parent_label) or self.root
        node.add_leaf(_format_span_label(span))

    def clear_trace(self) -> None:
        self.clear()
        self.root = self.add_root("Trace", expand=True)


def _format_span_label(span: "Span") -> str:
    """Span → 节点 label 字符串。"""
    if span.end_time:
        return f"{span.name}  [{span.duration_ms}ms]"
    return f"{span.name}  [...]"


def _find_child(node: TreeNode, label: str) -> TreeNode | None:
    for child in node.children:
        if str(child.label).startswith(label):
            return child
    return None
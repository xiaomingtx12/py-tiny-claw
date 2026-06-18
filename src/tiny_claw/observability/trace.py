"""轻量级链路追踪系统：基于 Span Tree 记录 Agent 的完整执行决策路径。

参考 ref_docs/19｜洞察黑盒：为Agent引入Tracing机制复盘失败决策路径.md。

设计：
- Span：追踪树中的一个时间节点，记录 start_time / end_time / duration_ms / attributes
- start_span / end_span：利用 contextvars 实现跨调用栈的 Span 级联（类似 Go 的 context.WithValue）
- export_trace_to_file：将 Root Span 序列化为 JSON 文件

注意：ContextVar 在 ThreadPoolExecutor 子线程中**不会**自动传播（Python < 3.12）。
因此 start_span() 提供了可选的 parent_span 参数，允许调用方显式传递父节点。
engine/loop.py 在并发执行工具时会通过此参数传入当前 Turn Span。
"""

from __future__ import annotations

import datetime
import json
import logging
import time
from contextvars import ContextVar
from pathlib import Path
from threading import Lock
from typing import Any

logger = logging.getLogger(__name__)

# contextvars 实现跨调用栈的 Span 级联（类似 Go context.Context）
_current_span: ContextVar["Span | None"] = ContextVar("trace_current_span", default=None)


class Span:
    """链路追踪中的一个时间跨度节点。"""

    def __init__(self, name: str) -> None:
        self.name = name
        self.start_time = time.time()
        self.end_time: float = 0.0
        self.duration_ms: int = 0
        self.attributes: dict[str, Any] = {}
        self.children: list[Span] = []
        self.parent: Span | None = None
        self._lock = Lock()

    def end(self) -> None:
        self.end_time = time.time()
        self.duration_ms = int((self.end_time - self.start_time) * 1000)

    def add_attr(self, key: str, value: Any) -> None:
        with self._lock:
            self.attributes[key] = value

    def add_child(self, child: "Span") -> None:
        with self._lock:
            self.children.append(child)

    def to_dict(self) -> dict[str, Any]:
        with self._lock:
            result: dict[str, Any] = {
                "name": self.name,
                "start_time": _iso(self.start_time),
                "end_time": _iso(self.end_time) if self.end_time else None,
                "duration_ms": self.duration_ms,
            }
            if self.attributes:
                result["attributes"] = self.attributes.copy()
            if self.children:
                result["children"] = [c.to_dict() for c in self.children]
            return result


def start_span(
    name: str,
    parent_span: "Span | None" = None,
) -> Span:
    """开启一个新的追踪跨度，并将其级联到父节点。

    parent 优先级：
    1. 显式传入的 parent_span（用于 ThreadPoolExecutor 场景，ContextVar 无法传播时）
    2. 当前 contextvars 中的 span（单线程自动传播）
    """
    span = Span(name)

    parent = parent_span if parent_span is not None else _current_span.get()
    if parent is not None:
        parent.add_child(span)
        span.parent = parent

    # 把当前 span 设为新的"父"节点（仅在当前线程有效）
    _current_span.set(span)
    return span


def end_span(span: Span) -> None:
    """结束跨度并恢复父 Span。"""
    span.end()

    # 恢复到父 Span（而不是清空）
    current = _current_span.get()
    if current is span:
        _current_span.set(span.parent)


def current_span() -> Span | None:
    """获取当前上下文中活跃的 Span。"""
    return _current_span.get()


def export_trace_to_file(root_span: Span, work_dir: Path, session_id: str) -> str | None:
    """将整棵 Span 树序列化为 JSON 文件。

    返回生成的文件路径，失败时返回 None。
    """
    try:
        trace_dir = work_dir / ".claw" / "traces"
        trace_dir.mkdir(parents=True, exist_ok=True)

        filename = f"trace_{session_id}_{int(time.time())}.json"
        filepath = trace_dir / filename

        data = root_span.to_dict()
        filepath.write_text(
            json.dumps(data, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        logger.info("[Tracing] 执行回放链路已保存至 %s", filepath)
        return str(filepath)
    except Exception as exc:
        logger.warning("[Tracing] 导出 Trace 文件失败: %s", exc)
        return None


def _iso(ts: float) -> str:
    """Unix 时间戳 → ISO 8601 字符串。"""
    return datetime.datetime.fromtimestamp(ts).isoformat()

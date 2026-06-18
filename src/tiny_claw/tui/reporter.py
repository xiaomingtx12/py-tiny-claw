"""TUIReporter：把 engine 事件转成 Textual Message，跨线程投递到主线程。

设计要点：
- 实现 Reporter 协议，对 engine 完全透明
- 不感知任何 Textual widget，只调 app.post_message()
- 线程安全：所有回调都在 engine 的 worker 线程触发；post_message 内部会自动
  把消息 dispatch 到 App 的主事件循环
- 订阅 trace：每次回调时取 current_span()，把"活跃 span 名"附带在 message 里
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, TYPE_CHECKING

from tiny_claw.reporter.base import Reporter

if TYPE_CHECKING:
    from textual.app import App

    from tiny_claw.observability.trace import Span


# === Textual Message 类型定义 ===

@dataclass
class ThinkingMsg:
    """Engine 进入 Thinking 阶段。"""


@dataclass
class ToolCallMsg:
    """Engine 决定调用一个工具。"""

    tool_name: str
    arguments: dict[str, Any]


@dataclass
class ToolResultMsg:
    """工具执行完毕返回结果。"""

    tool_name: str
    output: str
    is_error: bool


@dataclass
class AssistantMsg:
    """模型输出最终回答（不再调工具）。"""

    content: str


@dataclass
class StepFinishedMsg:
    """一整轮（Turn）结束：可用于刷新 status / trace。"""

    step: int
    active_span_name: str | None = None
    active_span_duration_ms: int = 0


@dataclass
class FinishedMsg:
    """整个 run_once 结束。"""

    final_span: Any = None  # 可能是 Span 或 None
    span_dict: dict | None = None  # 序列化结果，给 TraceTree 渲染


# === Reporter 实现 ===

class TUIReporter(Reporter):
    """把 engine 事件转成 Textual Message 投递到 App。

    用法：
        app = TUIApp(...)
        reporter = TUIReporter(app)
        engine = AgentEngine(provider, registry, ...)
        engine.run_once(session, reporter=reporter)
    """

    def __init__(self, app: "App") -> None:
        self._app = app
        self._step = 0

    # --- Reporter 协议实现 ---

    def on_thinking(self) -> None:
        self._app.post_message(ThinkingMsg())

    def on_tool_call(self, tool_name: str, arguments: dict[str, Any]) -> None:
        self._app.post_message(ToolCallMsg(tool_name=tool_name, arguments=arguments))

    def on_tool_result(self, tool_name: str, output: str, is_error: bool) -> None:
        self._app.post_message(
            ToolResultMsg(tool_name=tool_name, output=output, is_error=is_error)
        )

    def on_message(self, content: str) -> None:
        self._app.post_message(AssistantMsg(content=content))

    def finish(self) -> None:
        """Reporter.finish 在 run_once 末尾被 engine 调用。"""
        from tiny_claw.observability.trace import current_span

        span = current_span()
        self._step += 1
        self._app.post_message(
            StepFinishedMsg(
                step=self._step,
                active_span_name=span.name if span else None,
                active_span_duration_ms=span.duration_ms if span else 0,
            )
        )
        self._app.post_message(
            FinishedMsg(final_span=span, span_dict=span.to_dict() if span else None)
        )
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

from textual.message import Message

from tiny_claw.reporter.base import Reporter

if TYPE_CHECKING:
    from textual.app import App

    from tiny_claw.observability.trace import Span


# === Textual Message 类型定义 ===

class ThinkingMsg(Message):
    """Engine 进入 Thinking 阶段。"""


class ToolCallMsg(Message):
    """Engine 决定调用一个工具。"""

    def __init__(self, tool_name: str, arguments: dict[str, Any]) -> None:
        super().__init__()
        self.tool_name = tool_name
        self.arguments = arguments


class ToolResultMsg(Message):
    """工具执行完毕返回结果。"""

    def __init__(self, tool_name: str, output: str, is_error: bool) -> None:
        super().__init__()
        self.tool_name = tool_name
        self.output = output
        self.is_error = is_error


class AssistantMsg(Message):
    """模型输出最终回答（不再调工具）。"""

    def __init__(self, content: str) -> None:
        super().__init__()
        self.content = content


class StepFinishedMsg(Message):
    """一整轮（Turn）结束：可用于刷新 status / trace。"""

    def __init__(self, step: int, active_span_name: str | None = None, active_span_duration_ms: int = 0) -> None:
        super().__init__()
        self.step = step
        self.active_span_name = active_span_name
        self.active_span_duration_ms = active_span_duration_ms


class FinishedMsg(Message):
    """整个 run_once 结束。"""

    def __init__(self, final_span: Any = None, span_dict: dict | None = None) -> None:
        super().__init__()
        self.final_span = final_span
        self.span_dict = span_dict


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
        # 记录每次回调时的活跃 span；在 finish() 时沿 parent 链回溯到 root。
        self._last_active_span: "Span | None" = None

    def _remember_active_span(self) -> None:
        """记录当前活跃 span（不修改它）。"""
        from tiny_claw.observability.trace import current_span

        self._last_active_span = current_span()

    # --- Reporter 协议实现 ---

    def on_thinking(self) -> None:
        self._remember_active_span()
        self._app.post_message(ThinkingMsg())

    def on_tool_call(self, tool_name: str, arguments: dict[str, Any]) -> None:
        self._remember_active_span()
        self._app.post_message(ToolCallMsg(tool_name=tool_name, arguments=arguments))

    def on_tool_result(self, tool_name: str, output: str, is_error: bool) -> None:
        self._remember_active_span()
        self._app.post_message(
            ToolResultMsg(tool_name=tool_name, output=output, is_error=is_error)
        )

    def on_message(self, content: str) -> None:
        self._remember_active_span()
        self._app.post_message(AssistantMsg(content=content))

    def finish(self) -> None:
        """Reporter.finish 在 run_once 末尾被 engine 调用。

        注意：此时 engine 已经执行了 end_span(root)，ContextVar 的 current_span
        已经被切回 None。所以用 _last_active_span 沿 parent 链回溯到 root。
        """
        # 沿 parent 链找 root
        root = self._last_active_span
        while root is not None and root.parent is not None:
            root = root.parent

        self._step += 1
        # 即使没找到 root 也要发 StepFinishedMsg
        if self._last_active_span is not None:
            self._app.post_message(
                StepFinishedMsg(
                    step=self._step,
                    active_span_name=self._last_active_span.name,
                    active_span_duration_ms=self._last_active_span.duration_ms,
                )
            )
        self._app.post_message(
            FinishedMsg(
                final_span=root,
                span_dict=root.to_dict() if root else None,
            )
        )
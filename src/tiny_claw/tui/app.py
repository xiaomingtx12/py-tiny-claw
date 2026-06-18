"""TUI App 装配入口。

职责：
- 构造 Textual App
- 加载 SettingsStore
- 装配 engine / registry / session / reporter / runner
- 把 widgets 拼起来，处理跨线程事件
- 提供 CLI 入口（from_args）

不做：widgets 实现（在 widgets/*）、runner 细节（在 runner.py）、reporter 细节。
"""

from __future__ import annotations

import argparse
from concurrent.futures import Future
from pathlib import Path
from typing import TYPE_CHECKING

from textual.app import App
from textual.binding import Binding
from textual.containers import Horizontal
from textual.message import Message
from textual.widgets import Header

from .reporter import (
    AssistantMsg,
    FinishedMsg,
    StepFinishedMsg,
    ThinkingMsg,
    ToolCallMsg,
    ToolResultMsg,
)
from .runner import TuiRunner
from .settings import SettingsStore
from .widgets.chat import ChatLog
from .widgets.info_bar import InfoBar
from .widgets.input import PromptInput
from .widgets.status import StatusBar
from .widgets.trace import TraceTree

if TYPE_CHECKING:
    pass


class TUIApp(App):
    """tiny-claw 终端交互入口。"""

    TITLE = "tiny-claw"
    SUB_TITLE = "Agent Harness"

    CSS = """
    Screen {
        layout: vertical;
    }
    #main-row {
        height: 1fr;
    }
    """

    BINDINGS = [
        Binding("ctrl+c", "quit", "Quit", show=True),
        Binding("ctrl+l", "clear_chat", "Clear", show=True),
        # Tab 绑回 settings，但仅在输入框未聚焦时（避免吞掉 textarea 的 Tab 缩进）
        Binding("tab", "toggle_settings", "Settings", priority=True),
        # p / m 设 priority=True：先于 TextArea 的字符输入处理
        # action_quick_provider / action_quick_model 内部还会再检查输入框是否聚焦
        Binding("p", "quick_provider", "Provider", priority=True),
        Binding("m", "quick_model", "Model", priority=True),
    ]

    def __init__(
        self,
        settings: SettingsStore | None = None,
        work_dir: Path | None = None,
    ) -> None:
        super().__init__()
        self._settings = settings or SettingsStore.load_or_default()
        self._work_dir = work_dir or Path(self._settings.workspace).resolve()
        self._runner: TuiRunner | None = None
        self._session = None  # 真实 session（用于读取 cost/tokens）
        self._step = 0
        self._busy = False

    @classmethod
    def from_args(cls, args: argparse.Namespace) -> "TUIApp":
        """从 CLI 参数构造 TUIApp。

        注意：engine / runner 在 on_mount 里 lazy 构建（worker 线程）
        """
        settings = SettingsStore.load_or_default()
        work_dir = Path(args.dir).resolve()
        settings.workspace = str(work_dir)
        return cls(settings=settings, work_dir=work_dir)

    # === compose ===

    def compose(self) -> None:
        yield Header(show_clock=False)
        yield InfoBar(id="info-bar")
        with Horizontal(id="main-row"):
            yield ChatLog(id="chat-log")
            yield TraceTree()
        yield PromptInput(on_submit=self._handle_prompt)
        yield StatusBar(id="status-bar")

    # === lifecycle ===

    def on_mount(self) -> None:
        chat = self.query_one(ChatLog)
        chat.write_assistant(
            "tiny-claw TUI 已就绪\n"
            "  ⏎ Enter 发送   Tab 打开设置   p 切换 Provider   m 切换 Model\n"
            "  Ctrl+L 清屏   Ctrl+C 退出"
        )
        self._refresh_info_bar()
        self._refresh_status()

        # Lazy 构建 engine / runner
        try:
            self._init_engine()
        except Exception as exc:
            chat.write_assistant(f"[初始化失败] {type(exc).__name__}: {exc}")

    def _refresh_info_bar(self) -> None:
        """刷新顶部信息条：workspace / provider / model。"""
        bar = self.query_one(InfoBar)
        bar.update_info(
            workspace=str(self._work_dir),
            provider=self._settings.provider,
            model=self._settings.model or "(default)",
        )

    def on_unmount(self) -> None:
        if self._runner is not None:
            self._runner.shutdown()
        self._settings.save()

    # === 引擎装配 ===

    def _init_engine(self) -> None:
        """用当前 settings 构造 engine / session / runner。"""
        from tiny_claw.cli import create_provider, _build_middleware_chain
        from tiny_claw.engine import AgentEngine
        from tiny_claw.observability import CostTracker
        from tiny_claw.session import Session
        from tiny_claw.tools import (
            BashTool,
            EditFileTool,
            ListDirTool,
            ReadFileTool,
            ReadSkillTool,
            ToolRegistry,
            WriteFileTool,
        )
        from tiny_claw.context import PromptComposer

        work_dir = self._work_dir

        session = Session(session_id="tui_session", work_dir=work_dir)

        registry = ToolRegistry()
        registry.register(ListDirTool(work_dir))
        registry.register(ReadFileTool(work_dir))
        registry.register(WriteFileTool(work_dir))
        registry.register(BashTool(work_dir))
        registry.register(EditFileTool(work_dir))

        composer = PromptComposer(work_dir)
        registry.register(ReadSkillTool(composer.skill_loader))
        registry.set_middleware_chain(_build_middleware_chain(enable_approval=False))

        provider = create_provider(self._settings.provider, self._settings.model or None)
        tracked = CostTracker(provider, session=session)
        engine = AgentEngine(provider=tracked, registry=registry)

        from tiny_claw.tui.reporter import TUIReporter

        reporter = TUIReporter(self)
        self._runner = TuiRunner(engine=engine, session=session, reporter=reporter)
        self._session = session

    # === 业务事件 ===

    def _handle_prompt(self, value: str) -> None:
        """用户按 Enter。"""
        if self._runner is None:
            self.query_one(ChatLog).write_assistant("[错误] 引擎未初始化")
            return
        if self._busy:
            self.query_one(ChatLog).write_assistant("[忙] 上一轮还没结束，请稍等")
            return

        self.query_one(ChatLog).write_user(value)
        self._set_busy(True)
        try:
            future = self._runner.submit(value)
            future.add_done_callback(self._on_run_done)
        except RuntimeError as exc:
            self._set_busy(False)
            self.query_one(ChatLog).write_assistant(f"[提交失败] {exc}")

    def _on_run_done(self, future: Future) -> None:
        """worker 线程结束后的回调（仍在 worker 线程）。"""
        try:
            future.result()
        except Exception as exc:
            # 跨线程把异常发到主线程
            self.post_message(_ErrorMsg(repr(exc)))
        finally:
            self.post_message(_IdleMsg())

    # === 跨线程事件处理（主线程） ===

    def on_thinking_msg(self, message: ThinkingMsg) -> None:
        self.query_one(ChatLog).write_thinking(step=self._step + 1)

    def on_tool_call_msg(self, message: ToolCallMsg) -> None:
        self.query_one(ChatLog).write_tool_call(message.tool_name, message.arguments)

    def on_tool_result_msg(self, message: ToolResultMsg) -> None:
        self.query_one(ChatLog).write_tool_result(
            message.tool_name, message.output, message.is_error
        )

    def on_assistant_msg(self, message: AssistantMsg) -> None:
        self.query_one(ChatLog).write_assistant(message.content)

    def on_step_finished_msg(self, message: StepFinishedMsg) -> None:
        self._step = message.step
        self._refresh_status()

    def on_finished_msg(self, message: FinishedMsg) -> None:
        """整轮 run_once 结束：把 Span Tree 整体渲染到 TraceTree。

        渲染是 polish 项：失败不应阻塞 chat 流程。
        """
        try:
            if message.span_dict is not None:
                self._render_trace_from_dict(message.span_dict)
        except Exception:
            # Trace 渲染失败静默（可能是 widget 还没完全 mount）
            pass

    def on__idle_msg(self, message: "_IdleMsg") -> None:
        self._set_busy(False)

    def on__error_msg(self, message: "_ErrorMsg") -> None:
        self.query_one(ChatLog).write_assistant(f"[运行异常] {message.text}")

    # === Span Tree 渲染 ===

    def _render_trace_from_dict(self, span_dict: dict) -> None:
        tree = self.query_one(TraceTree)
        tree._reset_root(_format_span_dict(span_dict))
        for child_dict in span_dict.get("children", []):
            child_node = tree.root.add(_format_span_dict(child_dict))
            _add_children_recursive(child_node, child_dict)

    # === 辅助 ===

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        self._refresh_status()

    def _refresh_status(self) -> None:
        """刷新 status bar：用真实 session 数据。"""
        status = self.query_one(StatusBar)
        cost = self._session.total_cost_cny if self._session else 0.0
        prompt_t = self._session.total_prompt_tokens if self._session else 0
        completion_t = self._session.total_completion_tokens if self._session else 0
        if self._busy:
            status.update_status(
                step=self._step,
                cost_yuan=cost,
                prompt_tokens=prompt_t,
                completion_tokens=completion_t,
                provider=self._settings.provider,
            )
        else:
            status.update_idle(provider=self._settings.provider)

    # === actions ===

    def action_clear_chat(self) -> None:
        self.query_one(ChatLog).clear_messages()

    def action_toggle_settings(self) -> None:
        """打开设置面板。输入框聚焦时不触发（避免吞掉 Tab 缩进）。"""
        if self._is_input_focused():
            return
        from .screens.settings import SettingsScreen

        self.push_screen(SettingsScreen(current=self._settings), self._on_settings_closed)

    def action_quick_provider(self) -> None:
        """仅在输入框未聚焦时触发：让用户仍可在 prompt 里输入 'p'。"""
        if self._is_input_focused():
            return
        from .screens.quick_switch import QuickSwitchScreen

        self.push_screen(
            QuickSwitchScreen(title="切换 Provider", current=self._settings.provider),
            self._on_provider_changed,
        )

    def action_quick_model(self) -> None:
        if self._is_input_focused():
            return
        from .screens.quick_switch import QuickSwitchScreen

        self.push_screen(
            QuickSwitchScreen(title="切换 Model", current=self._settings.model),
            self._on_model_changed,
        )

    def _is_input_focused(self) -> bool:
        """检查当前焦点是不是 PromptInput（输入框聚焦时，快捷键应失效以免误触）。"""
        try:
            return self.focused is self.query_one(PromptInput)
        except Exception:
            return False

    def _on_provider_changed(self, value: str | None) -> None:
        if not value:
            return
        self._settings.provider = value
        self._settings.model = ""  # model 重置（不同 provider 的 model 不通用）
        self._settings.save()
        self._init_engine()
        self.query_one(ChatLog).write_assistant(f"[已切换 Provider] {value}")
        self._refresh_info_bar()
        self._refresh_status()

    def _on_model_changed(self, value: str | None) -> None:
        if value is None:
            return
        self._settings.model = value
        self._settings.save()
        self._init_engine()
        self.query_one(ChatLog).write_assistant(f"[已切换 Model] {value or '(default)'}")
        self._refresh_info_bar()
        self._refresh_status()

    def _on_settings_closed(self, new_settings: "SettingsStore | None") -> None:
        if new_settings is None:
            return
        self._settings = new_settings
        self._settings.save()
        try:
            self._init_engine()
            self.query_one(ChatLog).write_assistant(
                f"[设置已应用] provider={self._settings.provider} "
                f"model={self._settings.model or '(default)'} "
                f"workspace={self._settings.workspace}"
            )
            self._refresh_info_bar()
            self._refresh_status()
        except Exception as exc:
            self.query_one(ChatLog).write_assistant(
                f"[应用失败] {type(exc).__name__}: {exc}"
            )


# === 内部 Message 类型（仅 TUIApp 内部使用） ===

class _IdleMsg(Message):
    """worker 线程结束 → 切回 idle。"""


class _ErrorMsg(Message):
    def __init__(self, text: str) -> None:
        super().__init__()
        self.text = text


# === Span dict → label helper ===

def _format_span_dict(d: dict) -> str:
    name = d.get("name", "?")
    duration = d.get("duration_ms", 0)
    icon = _span_icon(name)
    return f"{icon} {name}  [{duration}ms]"


def _add_children_recursive(node, span_dict: dict) -> None:
    for child_dict in span_dict.get("children", []):
        child_node = node.add(_format_span_dict(child_dict))
        _add_children_recursive(child_node, child_dict)


def _span_icon(name: str) -> str:
    """Span name → emoji 图标（与 TraceTree._span_icon 保持一致）。"""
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
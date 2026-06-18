"""TuiRunner：在后台线程跑 engine.run_once。

职责单一：把一条用户 prompt 灌进 session，然后调用 engine.run_once；
不感知 UI，不感知 widgets，不感知 Reporter 内部细节。

错误处理：worker 线程异常不会让 App 崩溃——用 future.result() 把异常
raise 回主线程，但会被 app.on_exception 捕获并显示。
"""

from __future__ import annotations

import threading
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from typing import TYPE_CHECKING

from tiny_claw.schema import Message, Role

if TYPE_CHECKING:
    from tiny_claw.engine import AgentEngine
    from tiny_claw.reporter import Reporter
    from tiny_claw.session import Session


class TuiRunner:
    """管理一个常驻 worker 线程 + 一个 ThreadPoolExecutor 提交任务。"""

    def __init__(
        self,
        engine: "AgentEngine",
        session: "Session",
        reporter: "Reporter",
    ) -> None:
        self._engine = engine
        self._session = session
        self._reporter = reporter
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="claw-runner")
        self._current: Future | None = None
        self._lock = threading.Lock()

    def submit(self, user_prompt: str) -> Future:
        """提交一次 run_once，返回 future。"""
        with self._lock:
            if self._current is not None and not self._current.done():
                raise RuntimeError("已有任务在跑，请等当前轮结束")

            self._session.append(Message(role=Role.USER, content=user_prompt))
            self._current = self._executor.submit(self._run_once_safe)

        return self._current

    def shutdown(self) -> None:
        self._executor.shutdown(wait=False, cancel_futures=False)

    # --- internals ---

    def _run_once_safe(self) -> None:
        try:
            self._engine.run_once(self._session, reporter=self._reporter)
        except Exception:
            # 把异常 raise 到 future；调用方 .result() 时会看到
            raise
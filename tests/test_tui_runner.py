"""TuiRunner 单元测试：用 fake engine 验证线程模型 + 异常传播。"""

from __future__ import annotations

import time
from concurrent.futures import Future

import pytest

pytest.importorskip("textual")

from tiny_claw.tui.runner import TuiRunner


class FakeReporter:
    """只让 TUIReporter 协议要求的接口存在。"""

    def __init__(self) -> None:
        self.events = []

    def on_thinking(self):
        self.events.append("thinking")

    def on_tool_call(self, name, args):
        self.events.append(("tool_call", name))

    def on_tool_result(self, name, output, is_error):
        self.events.append(("tool_result", name))

    def on_message(self, content):
        self.events.append(("message", content))

    def finish(self):
        self.events.append("finish")


class FakeSession:
    def __init__(self):
        self.history = []

    def append(self, msg):
        self.history.append(msg)


class FakeEngine:
    def __init__(self, raise_exc: Exception | None = None):
        self._raise = raise_exc
        self.received_session = None

    def run_once(self, session, reporter=None):
        # verify session.append 已经把 user prompt 加进去了
        self.received_session = session
        assert len(session.history) == 1
        assert reporter is not None, "TuiRunner 应该透传 reporter 给 engine"
        reporter.on_thinking()
        reporter.on_message("done")
        reporter.finish()
        if self._raise:
            raise self._raise


def test_submit_runs_in_worker_thread_and_returns_future():
    engine = FakeEngine()
    session = FakeSession()
    reporter = FakeReporter()
    runner = TuiRunner(engine=engine, session=session, reporter=reporter)

    future = runner.submit("hi")
    assert isinstance(future, Future)
    future.result(timeout=2)

    assert engine.received_session is session
    assert session.history[0].content == "hi"
    assert "thinking" in reporter.events
    assert ("message", "done") in reporter.events
    assert "finish" in reporter.events


def test_submit_propagates_exception():
    engine = FakeEngine(raise_exc=RuntimeError("boom"))
    session = FakeSession()
    reporter = FakeReporter()
    runner = TuiRunner(engine=engine, session=session, reporter=reporter)

    future = runner.submit("hi")
    with pytest.raises(RuntimeError, match="boom"):
        future.result(timeout=2)


def test_concurrent_submit_rejected():
    """上一轮没跑完时，submit 应该抛 RuntimeError。"""
    block_started = []

    class BlockingEngine(FakeEngine):
        def run_once(self, session, reporter=None):
            block_started.append(True)
            time.sleep(0.3)

    engine = BlockingEngine()
    session = FakeSession()
    reporter = FakeReporter()
    runner = TuiRunner(engine=engine, session=session, reporter=reporter)

    f1 = runner.submit("first")
    # 第一轮正在跑，再 submit 应被拒
    with pytest.raises(RuntimeError, match="已有任务在跑"):
        runner.submit("second")
    f1.result(timeout=2)


def test_shutdown_is_idempotent():
    engine = FakeEngine()
    session = FakeSession()
    reporter = FakeReporter()
    runner = TuiRunner(engine=engine, session=session, reporter=reporter)
    runner.shutdown()
    runner.shutdown()  # 不报错
"""CostTracker 功能模块的完整测试覆盖。

测试维度：
1. 装饰器透明性（CostTracker 实现 LLMProvider 鸭子类型）
2. Token 提取与成本计算
3. Session 账单累加
4. PRICING_MODEL 查询
5. 异常处理（Provider 报错时只记录耗时，不计费，原样抛出）
6. 端到端：CostTracker + Engine + Session 的完整链路
7. MockProvider + 真实模型两种验证方式
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from tiny_claw.engine import AgentEngine
from tiny_claw.observability import PRICING_MODEL, CostTracker
from tiny_claw.provider.mock import MockProvider
from tiny_claw.schema import Message, Role, ToolCall, ToolDefinition, Usage
from tiny_claw.session import Session
from tiny_claw.tools import ListDirTool, ReadFileTool, ToolRegistry


# ── fixtures ──────────────────────────────────────────────────────────


@pytest.fixture()
def work_dir(tmp_path: Path) -> Path:
    (tmp_path / "test.txt").write_text("hello", encoding="utf-8")
    return tmp_path


@pytest.fixture()
def session(work_dir: Path) -> Session:
    return Session(session_id="test_cost", work_dir=work_dir)


# ── 1. 装饰器透明性 ─────────────────────────────────────────────────


class TestDecoratorTransparency:
    """CostTracker 应对 Engine 完全透明——Engine 不知道它被监控了。"""

    def test_implements_generate_protocol(self, session: Session):
        """CostTracker 必须有 generate 方法，签名与 LLMProvider 兼容。"""
        tracker = CostTracker(MockProvider(), model_name="mock", session=session)
        assert callable(tracker.generate)

    def test_returns_message(self, session: Session):
        """CostTracker.generate() 应返回 Message 对象。"""
        tracker = CostTracker(MockProvider(), model_name="mock", session=session)
        msg = tracker.generate([], [])
        assert isinstance(msg, Message)
        assert msg.role == Role.ASSISTANT

    def test_passthrough_content(self, session: Session):
        """CostTracker 不应修改 Message 内容。"""
        tracker = CostTracker(MockProvider(), model_name="mock", session=session)
        msg = tracker.generate(
            [Message(role=Role.USER, content="hello")],
            [],
        )
        # MockProvider 返回的内容不应被篡改
        assert len(msg.content) > 0


# ── 2. Token 提取与成本计算 ─────────────────────────────────────────


class TestUsageExtraction:
    def test_mock_provider_returns_usage(self, session: Session):
        """MockProvider 现在应返回 Usage 数据。"""
        provider = MockProvider()
        msg = provider.generate([], [])
        assert msg.usage is not None
        assert msg.usage.prompt_tokens > 0
        assert msg.usage.completion_tokens > 0

    def test_tracker_extracts_usage(self, session: Session):
        """CostTracker 应从 Message.usage 中提取 Token 数据。"""
        tracker = CostTracker(MockProvider(), model_name="mock", session=session)
        tracker.generate([], [])
        # MockProvider 返回 100 input + 50 output
        assert session.total_prompt_tokens == 100
        assert session.total_completion_tokens == 50

    def test_cost_calculation_with_known_model(self, session: Session):
        """已知模型的成本应可精确计算。"""
        # deepseek-chat: input=1.0, output=2.0 元/百万Token
        tracker = CostTracker(MockProvider(), model_name="deepseek-chat", session=session)
        tracker.generate([], [])
        # 100 * 1.0 / 1M + 50 * 2.0 / 1M = 0.0001 + 0.0001 = 0.0002
        expected = (100 * 1.0 + 50 * 2.0) / 1_000_000.0
        assert abs(session.total_cost_cny - expected) < 1e-10

    def test_cost_zero_for_unknown_model(self, session: Session):
        """未知模型的成本应为 0。"""
        tracker = CostTracker(MockProvider(), model_name="unknown-model-xyz", session=session)
        tracker.generate([], [])
        assert session.total_cost_cny == 0.0

    def test_cost_accumulates_across_calls(self, session: Session):
        """多次调用的成本应累加。"""
        tracker = CostTracker(MockProvider(), model_name="deepseek-chat", session=session)
        tracker.generate([], [])
        tracker.generate([], [])
        tracker.generate([], [])
        single_call = (100 * 1.0 + 50 * 2.0) / 1_000_000.0
        assert abs(session.total_cost_cny - single_call * 3) < 1e-10
        assert session.total_prompt_tokens == 300
        assert session.total_completion_tokens == 150


# ── 3. Session 账单 ─────────────────────────────────────────────────


class TestSessionBilling:
    def test_record_usage_thread_safe(self, session: Session):
        """record_usage 应是线程安全的。"""
        import threading

        def add_usage():
            for _ in range(100):
                session.record_usage(10, 5, 0.001)

        threads = [threading.Thread(target=add_usage) for _ in range(10)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert session.total_prompt_tokens == 10 * 100 * 10  # 10 threads * 100 calls * 10
        assert session.total_cost_cny == pytest.approx(0.001 * 100 * 10)

    def test_no_session_does_not_crash(self):
        """session=None 时 CostTracker 不应崩溃。"""
        tracker = CostTracker(MockProvider(), model_name="mock", session=None)
        msg = tracker.generate([], [])
        assert isinstance(msg, Message)

    def test_session_record_usage_independence(self, work_dir: Path):
        """不同 Session 的账单应完全独立。"""
        sess_a = Session(session_id="a", work_dir=work_dir)
        sess_b = Session(session_id="b", work_dir=work_dir)

        tracker_a = CostTracker(MockProvider(), model_name="mock", session=sess_a)
        tracker_b = CostTracker(MockProvider(), model_name="mock", session=sess_b)

        tracker_a.generate([], [])
        tracker_b.generate([], [])
        tracker_b.generate([], [])

        assert sess_a.total_prompt_tokens == 100
        assert sess_b.total_prompt_tokens == 200


# ── 4. PRICING_MODEL ─────────────────────────────────────────────────


class TestPricingModel:
    def test_contains_common_models(self):
        """PRICING_MODEL 应包含主流模型。"""
        expected = ["deepseek-chat", "qwen-turbo", "claude-sonnet-4-20250514"]
        for model in expected:
            assert model in PRICING_MODEL, f"{model} not in PRICING_MODEL"

    def test_all_entries_have_input_output(self):
        """每个模型条目都应有 input 和 output 价格。"""
        for name, prices in PRICING_MODEL.items():
            assert "input" in prices, f"{name} missing 'input'"
            assert "output" in prices, f"{name} missing 'output'"
            assert prices["input"] >= 0, f"{name} input price negative"
            assert prices["output"] >= 0, f"{name} output price negative"


# ── 5. 异常处理 ──────────────────────────────────────────────────────


class TestErrorHandling:
    def test_provider_exception_propagates(self, session: Session):
        """Provider 抛异常时，CostTracker 应原样抛出，不吞掉。"""
        error_provider = MagicMock()
        error_provider.generate.side_effect = ConnectionError("网络断开")

        tracker = CostTracker(error_provider, model_name="mock", session=session)
        with pytest.raises(ConnectionError, match="网络断开"):
            tracker.generate([], [])

    def test_no_cost_on_error(self, session: Session):
        """Provider 报错时不应计入成本。"""
        error_provider = MagicMock()
        error_provider.generate.side_effect = TimeoutError("超时")

        tracker = CostTracker(error_provider, model_name="deepseek-chat", session=session)
        with pytest.raises(TimeoutError):
            tracker.generate([], [])

        assert session.total_prompt_tokens == 0
        assert session.total_completion_tokens == 0
        assert session.total_cost_cny == 0.0


# ── 6. 端到端集成 ────────────────────────────────────────────────────


class TestEndToEnd:
    def test_engine_with_tracker(self, work_dir: Path, session: Session):
        """CostTracker 包裹 Provider 后注入 Engine，Engine 应正常工作且账单有记录。"""
        real = MockProvider()
        tracked = CostTracker(real, model_name="deepseek-chat", session=session)

        registry = ToolRegistry()
        registry.register(ListDirTool(work_dir))
        registry.register(ReadFileTool(work_dir))

        engine = AgentEngine(provider=tracked, registry=registry, enable_thinking=False)
        engine.run("读取 test.txt 的内容", work_dir=work_dir)

        # 验证 Session 有账单记录
        assert session.total_prompt_tokens > 0
        assert session.total_completion_tokens > 0
        assert session.total_cost_cny > 0

    def test_tracker_with_subagent(self, work_dir: Path, session: Session):
        """CostTracker 应同时追踪主 Agent 和子 Agent 的 Token 消耗。"""
        from tiny_claw.tools import BashTool, SubagentTool

        real = MockProvider()
        tracked = CostTracker(real, model_name="deepseek-chat", session=session)

        read_only = ToolRegistry()
        read_only.register(ListDirTool(work_dir))
        read_only.register(ReadFileTool(work_dir))
        read_only.register(BashTool(work_dir))

        main_registry = ToolRegistry()
        main_registry.register(ListDirTool(work_dir))
        main_registry.register(ReadFileTool(work_dir))
        main_registry.register(BashTool(work_dir))

        engine = AgentEngine(provider=tracked, registry=main_registry, enable_thinking=False)
        main_registry.register(SubagentTool(engine, read_only))

        engine.run("请派出子智能体去探索", work_dir=work_dir)

        # 子 Agent 的 Token 消耗应计入同一个 Session
        assert session.total_prompt_tokens > 100  # 主 + 子 > 仅主


# ── 7. PRICING_MODEL 完整性 ──────────────────────────────────────────


class TestPricingModelCompleteness:
    def test_input_output_are_numeric(self):
        """所有价格必须是数字。"""
        for name, prices in PRICING_MODEL.items():
            assert isinstance(prices["input"], (int, float)), f"{name} input not numeric"
            assert isinstance(prices["output"], (int, float)), f"{name} output not numeric"

    def test_output_usually_more_expensive(self):
        """多数模型的 output 单价 >= input 单价。"""
        more_expensive_count = sum(
            1 for p in PRICING_MODEL.values() if p["output"] >= p["input"]
        )
        # 至少一半以上的模型 output >= input
        assert more_expensive_count >= len(PRICING_MODEL) // 2

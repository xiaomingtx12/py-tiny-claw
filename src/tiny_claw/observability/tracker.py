"""Cost Tracker：装饰器模式实现无侵入式 API 成本与耗时追踪。

参考 ref_docs/18｜成本与状态追踪：在Harness层拦截并记录Token消耗与执行耗时.md。

设计：
- CostTracker 本身实现 LLMProvider 协议（鸭子类型），对 Engine 完全透明
- 拦截 generate() 调用，记录耗时、提取 Usage，累加到 Session 账单
- PRICING_MODEL 维护不同模型的计费标准（人民币/百万 Token）
"""

from __future__ import annotations

import logging
import time
from collections.abc import Sequence
from typing import TYPE_CHECKING

from tiny_claw.provider.base import ToolChoice

if TYPE_CHECKING:
    from tiny_claw.provider.base import LLMProvider
    from tiny_claw.schema import Message, ToolDefinition
    from tiny_claw.session import Session

logger = logging.getLogger(__name__)

# 不同大模型的计费标准 (单位: 人民币/百万 Tokens)
PRICING_MODEL: dict[str, dict[str, float]] = {
    "glm-4.5-air": {"input": 1.0, "output": 1.0},
    "glm-4-flash": {"input": 0.01, "output": 0.01},
    "glm-4-plus": {"input": 5.0, "output": 5.0},
    "qwen-turbo": {"input": 0.3, "output": 0.6},
    "qwen-plus": {"input": 0.8, "output": 2.0},
    "qwen-max": {"input": 2.4, "output": 9.6},
    "deepseek-chat": {"input": 1.0, "output": 2.0},
    "deepseek-reasoner": {"input": 4.0, "output": 16.0},
    "minimax-abab6.5s": {"input": 0.5, "output": 1.0},
    "claude-sonnet-4-20250514": {"input": 21.0, "output": 105.0},
    "claude-opus-4-20250514": {"input": 105.0, "output": 525.0},
}


class CostTracker:
    """包装真实 LLMProvider 的装饰器中间件，拦截并记录 Token 消耗与执行耗时。

    用法：
        real = OpenAICompatibleProvider(config)
        tracked = CostTracker(real, model_name="glm-4.5-air", session=sess)
        engine = AgentEngine(tracked, ...)  # Engine 完全无感知
    """

    def __init__(
        self,
        next_provider: "LLMProvider",
        model_name: str = "",
        session: "Session | None" = None,
    ) -> None:
        self._next = next_provider
        # 优先使用外部显式传入的 model_name（用于 mock / 自定义场景）；
        # 否则直接从 wrapped provider 读取 self._next.model。
        # 这样 CLI 即便没传 --model 也能拿到真实的计费 key（如 deepseek-chat）。
        self._model = model_name or getattr(next_provider, "model", "")
        self._session = session

    def generate(
        self,
        messages: Sequence["Message"],
        available_tools: Sequence["ToolDefinition"],
        tool_choice: "ToolChoice" = "auto",
    ) -> "Message":
        # 1. 记录请求发起的时刻
        start = time.perf_counter()

        # 2. 调用真实的底层大模型
        try:
            resp = self._next.generate(messages, available_tools, tool_choice)
        except Exception:
            # 报错时只打印耗时，不计费，然后原样抛出
            latency = time.perf_counter() - start
            logger.warning("[Tracker] API 调用失败 | 耗时: %.3fs", latency)
            raise

        # 3. 计算耗时
        latency = time.perf_counter() - start

        # 4. 解析 Token 并计算成本
        if resp.usage is not None:
            prompt_tk = resp.usage.prompt_tokens
            completion_tk = resp.usage.completion_tokens
            cost = self._calc_cost(prompt_tk, completion_tk)

            logger.info(
                "[Tracker] API 调用完成 | 耗时: %.3fs | 输入: %d tk | 输出: %d tk | 花费: %.6f 元",
                latency, prompt_tk, completion_tk, cost,
            )

            # 累加到 Session 账单
            if self._session is not None:
                self._session.record_usage(prompt_tk, completion_tk, cost)
                logger.info(
                    "[Tracker] 当前会话 (%s) 累计花费: %.6f 元",
                    self._session.session_id, self._session.total_cost_cny,
                )
        else:
            logger.info("[Tracker] API 调用完成，但未返回 Usage 数据 | 耗时: %.3fs", latency)

        return resp

    def _calc_cost(self, prompt_tokens: int, completion_tokens: int) -> float:
        """根据 PRICING_MODEL 计算本次调用的人民币花费。"""
        prices = PRICING_MODEL.get(self._model)
        if prices is None:
            return 0.0
        return (
            prompt_tokens * prices["input"] + completion_tokens * prices["output"]
        ) / 1_000_000.0

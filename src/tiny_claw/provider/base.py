from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Sequence
from typing import Literal

from tiny_claw.schema import Message, ToolDefinition


# tool_choice 取值：
# - "auto"：模型自行决定是否调用工具（OpenAI 默认）
# - "none"：强制模型**不**调用工具，Thinking 阶段用，避免输出 DSML 伪 tool_call
# - "any"：强制模型必须调用至少一个工具
# - {"type": "function", "function": {"name": "xxx"}}：强制调用指定函数
ToolChoice = Literal["auto", "none", "any"] | dict


class LLMProvider(ABC):
    # 真实使用的模型名（PRICING_MODEL 的 key）。
    # CostTracker 通过这个属性读取计费 key，不再依赖 CLI 传字符串。
    # 具体 Provider 应在 __init__ 中从 config.model 填充。
    model: str = ""

    @abstractmethod
    def generate(
        self,
        messages: Sequence[Message],
        available_tools: Sequence[ToolDefinition],
        tool_choice: ToolChoice = "auto",
    ) -> Message:
        """调一次 LLM，返回 Assistant Message。

        参数：
        - messages：完整对话历史
        - available_tools：本轮可用的工具 schema；空 list 表示不传 tools
        - tool_choice：工具调用策略。"none" 强制模型不调工具（Thinking 阶段用）
        """
        raise NotImplementedError

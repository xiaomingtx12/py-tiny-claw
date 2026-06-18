from __future__ import annotations

from collections.abc import Sequence

from tiny_claw.provider import LLMProvider
from tiny_claw.schema import Message
from tiny_claw.thinking.dsml import extract_planned_tool_calls, strip_dsml


class ThinkingStage:
    """Thinking 阶段：强制模型做"无工具规划"。

    行为：
    1. 调 provider 时传 tool_choice="none" + 不传 tools，强制模型只能输出文本规划
    2. 返回前做后处理：
       - 从 content 提取 planned_tool_calls（应对 DeepSeek / Qwen 仍会输出 DSML 的边界）
       - strip_dsml：脱掉 DSML 标记，避免污染 Session 历史
    """

    def __init__(self, provider: LLMProvider) -> None:
        self.provider = provider

    def run(self, messages: Sequence[Message]) -> Message:
        raw = self.provider.generate(messages, [], tool_choice="none")
        # 后处理：从 content 提取结构化规划（即使传了 tool_choice="none"，部分模型
        # 仍会写 DSML 伪 tool_call；提取出来做 planning 信号）
        planned = extract_planned_tool_calls(raw.content) if raw.content else []
        # 清洗：把 DSML 标记从 content 脱掉
        cleaned_content = strip_dsml(raw.content) if raw.content else ""
        return Message(
            role=raw.role,
            content=cleaned_content,
            tool_calls=raw.tool_calls,
            tool_call_id=raw.tool_call_id,
            planned_tool_calls=planned or None,
        )

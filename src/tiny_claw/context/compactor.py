"""Context Compaction：阶梯降级式上下文压缩器，防止 LLM API 因超长上下文崩溃。

核心思想（参考 ref_docs/12）：
1. System Prompt 神圣不可侵犯。
2. 远期历史中的 ToolResult 文本：超过阈值时执行【全量掩码】（替换为占位说明）。
3. 远期历史中 Assistant 的长文：超过阈值时折叠为占位。
4. 短期保护区（Working Memory）内的 ToolResult 文本：超过阈值时执行【掐头去尾截断】。
5. 任何 ToolCall（包括 Assistant.tool_calls 和 Message.tool_call_id 关联关系）绝不被修改，
   这是维系 ReAct 逻辑链的关键。
"""

from __future__ import annotations

from collections.abc import Sequence
from copy import deepcopy

from tiny_claw.schema import Message, Role

# 第一道防线（远期历史）中触发掩码/折叠的长度阈值
_MASK_THRESHOLD = 200
# 第二道防线（短期保护区）中触发掐头去尾的长度阈值
_TRUNCATE_THRESHOLD = 1000
# 掐头去尾保留的前后段长度（对称保留）
_TRUNCATE_HEAD_TAIL = 500


def _safe_split_args(arguments: dict | str | None) -> str:
    """把 ToolCall.arguments 序列化成稳定字符串用于长度估算。

    arguments 通常是 dict；str(dict) 在 Python 3.7+ 是稳定的，但这里只用作长度估算，
    对内容没有强要求。
    """
    if arguments is None:
        return ""
    if isinstance(arguments, str):
        return arguments
    try:
        return str(arguments)
    except Exception:
        return ""


class Compactor:
    """阶梯降级式上下文压缩器，无状态：可被 Engine 在每轮调用 `compact()`。"""

    def __init__(
        self,
        max_chars: int = 8000,
        retain_last_msgs: int = 6,
    ) -> None:
        # max_chars <= 0 视为未启用压缩
        self.max_chars = max_chars
        # Working Memory 保护区：最近的 N 条消息走"短期"分支
        self.retain_last_msgs = retain_last_msgs

    def estimate_length(self, msgs: Sequence[Message]) -> int:
        """粗略估算当前上下文的总字符长度（content + tool_calls 名称/参数）。"""
        total = 0
        for msg in msgs:
            total += len(msg.content or "")
            for tc in msg.tool_calls:
                total += len(tc.name or "")
                total += len(_safe_split_args(tc.arguments))
        return total

    def compact(self, msgs: Sequence[Message]) -> list[Message]:
        """对消息数组做阶梯降级压缩。

        返回的是新列表，原始消息不会被原地修改。
        """
        if self.max_chars <= 0:
            return [deepcopy(m) for m in msgs]

        # 如果未超水位线，原样返回副本
        current_length = self.estimate_length(msgs)
        if current_length < self.max_chars:
            return [deepcopy(m) for m in msgs]

        msg_count = len(msgs)
        protect_start_index = msg_count - self.retain_last_msgs
        if protect_start_index < 0:
            protect_start_index = 0

        compacted: list[Message] = []
        for i, msg in enumerate(msgs):
            # 1. System Prompt 绝对不能动
            if msg.role == Role.SYSTEM:
                compacted.append(deepcopy(msg))
                continue

            new_msg = deepcopy(msg)
            is_in_working_memory = i >= protect_start_index

            # 2. 工具结果 (Observation / ToolResult)
            # 在 Python schema 中，ToolResult 是 role=USER 且 tool_call_id 不为空
            if msg.role == Role.USER and msg.tool_call_id:
                if not is_in_working_memory:
                    # 第一道防线：远期历史 → 全量掩码
                    if len(msg.content) > _MASK_THRESHOLD:
                        new_msg.content = (
                            f"...[为了节省内存，早期的工具输出已被系统强制清理。"
                            f"原始长度: {len(msg.content)} 字节]..."
                        )
                else:
                    # 第二道防线：短期记忆 → 掐头去尾截断
                    if len(msg.content) > _TRUNCATE_THRESHOLD:
                        head = msg.content[:_TRUNCATE_HEAD_TAIL]
                        tail = msg.content[-_TRUNCATE_HEAD_TAIL:]
                        dropped = len(msg.content) - _TRUNCATE_THRESHOLD
                        new_msg.content = (
                            f"{head}\n\n...[内容过长，中间 {dropped} "
                            f"字节已被系统截断]...\n\n{tail}"
                        )
            # 3. Assistant 冗长推理/文本
            elif msg.role == Role.ASSISTANT and msg.content:
                if not is_in_working_memory and len(msg.content) > _MASK_THRESHOLD:
                    new_msg.content = "...[早期的推理思考过程已折叠]..."

            # 注意：msg.tool_calls / msg.tool_call_id 在 deepcopy 后保留完整，
            # 不会受到任何修改，逻辑链安全。
            compacted.append(new_msg)

        return compacted

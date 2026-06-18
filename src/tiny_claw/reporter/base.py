"""Agent 引擎向外界输出信息的抽象接口。

注入不同实现即可切换 CLI、飞书、钉钉、WebSocket 等交互渠道。

注意：Reporter 抽象只关心"单向事件流"（on_thinking / on_tool_call / ...）。
审批相关的"双向人类通道"已经迁到 tiny_claw.human_in_the_loop.HumanChannel。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any


class Reporter(ABC):
    """Agent 引擎向外界输出信息的抽象接口。"""

    @abstractmethod
    def on_thinking(self) -> None:
        """模型开始慢思考（Thinking 阶段）时调用。"""
        ...

    @abstractmethod
    def on_tool_call(self, tool_name: str, arguments: dict[str, Any]) -> None:
        """模型决定调用工具时调用。"""
        ...

    @abstractmethod
    def on_tool_result(self, tool_name: str, output: str, is_error: bool) -> None:
        """工具执行完毕返回结果时调用。"""
        ...

    @abstractmethod
    def on_message(self, content: str) -> None:
        """模型输出纯文本回答（阶段总结或最终回复）时调用。"""
        ...

    def finish(self) -> None:
        """当前轮次结束后调用，用于 flush 缓冲区或清理资源。

        默认为空操作。飞书流式 Reporter 等需要异步刷新的实现应覆盖此方法。
        """
        pass

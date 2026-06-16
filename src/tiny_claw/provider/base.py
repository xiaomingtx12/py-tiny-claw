from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Sequence

from tiny_claw.schema import Message, ToolDefinition


class LLMProvider(ABC):
    @abstractmethod
    def generate(
        self,
        messages: Sequence[Message],
        available_tools: Sequence[ToolDefinition],
    ) -> Message:
        raise NotImplementedError

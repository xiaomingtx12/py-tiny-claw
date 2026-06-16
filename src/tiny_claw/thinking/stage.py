from __future__ import annotations

from collections.abc import Sequence

from tiny_claw.provider import LLMProvider
from tiny_claw.schema import Message


class ThinkingStage:
    def __init__(self, provider: LLMProvider) -> None:
        self.provider = provider

    def run(self, messages: Sequence[Message]) -> Message:
        return self.provider.generate(messages, [])

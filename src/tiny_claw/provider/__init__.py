from .base import LLMProvider
from .config import (
    ProviderConfig,
    anthropic_config,
    deepseek_config,
    minimax_config,
    openai_compatible_config,
    qwen_config,
)
from .mock import MockProvider

__all__ = [
    "AnthropicProvider",
    "LLMProvider",
    "MockProvider",
    "OpenAICompatibleProvider",
    "ProviderConfig",
    "anthropic_config",
    "deepseek_config",
    "minimax_config",
    "openai_compatible_config",
    "qwen_config",
]


def __getattr__(name: str):
    if name == "AnthropicProvider":
        from .anthropic_provider import AnthropicProvider

        return AnthropicProvider
    if name == "OpenAICompatibleProvider":
        from .openai_compatible import OpenAICompatibleProvider

        return OpenAICompatibleProvider
    raise AttributeError(name)

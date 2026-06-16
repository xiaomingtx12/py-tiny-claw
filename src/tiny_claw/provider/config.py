from __future__ import annotations

from dataclasses import dataclass
import os


@dataclass(frozen=True, slots=True)
class ProviderConfig:
    model: str
    api_key: str | None = None
    base_url: str | None = None
    max_tokens: int = 4096
    enable_model_thinking: bool = True
    provider_name: str = "provider"


def anthropic_config(model: str | None = None) -> ProviderConfig:
    return ProviderConfig(
        model=model or os.getenv("ANTHROPIC_MODEL", "claude-opus-4-8"),
        api_key=os.getenv("ANTHROPIC_API_KEY"),
        base_url=os.getenv("ANTHROPIC_BASE_URL"),
        provider_name="Anthropic",
    )


def openai_compatible_config(model: str | None = None) -> ProviderConfig:
    return ProviderConfig(
        model=model or os.getenv("OPENAI_COMPATIBLE_MODEL", "glm-4.7"),
        api_key=os.getenv("OPENAI_COMPATIBLE_API_KEY") or os.getenv("ZHIPU_API_KEY"),
        base_url=os.getenv("OPENAI_COMPATIBLE_BASE_URL") or "https://open.bigmodel.cn/api/paas/v4/",
        provider_name="OpenAI 兼容",
    )


def qwen_config(model: str | None = None) -> ProviderConfig:
    return ProviderConfig(
        model=model or os.getenv("QWEN_MODEL", "qwen-plus"),
        api_key=os.getenv("QWEN_API_KEY"),
        base_url=os.getenv("QWEN_BASE_URL", "https://dashscope.aliyuncs.com/compatible-mode/v1"),
        provider_name="千问",
    )

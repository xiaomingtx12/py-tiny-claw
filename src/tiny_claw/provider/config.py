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


def minimax_config(model: str | None = None) -> ProviderConfig:
    """minimax 大模型：OpenAI 兼容协议（/chat/completions）。

    复用 OpenAI SDK，零新增依赖。
    """
    return ProviderConfig(
        model=model or os.getenv("MINIMAX_MODEL", "MiniMax-M2.7"),
        api_key=os.getenv("MINIMAX_API_KEY"),
        base_url=os.getenv("MINIMAX_BASE_URL", "https://api.minimaxi.com"),
        provider_name="minimax",
    )


def deepseek_config(model: str | None = None) -> ProviderConfig:
    """DeepSeek：OpenAI 兼容协议（/chat/completions）。复用 OpenAI SDK。"""
    return ProviderConfig(
        model=model or os.getenv("DEEPSEEK_MODEL", "deepseek-chat"),
        api_key=os.getenv("DEEPSEEK_API_KEY"),
        base_url=os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com"),
        provider_name="DeepSeek",
    )

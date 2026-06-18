from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from tiny_claw.schema import Message, Role, ToolCall, ToolDefinition

from .base import LLMProvider, ToolChoice
from .config import ProviderConfig


class AnthropicProvider(LLMProvider):
    def __init__(self, config: ProviderConfig) -> None:
        try:
            import anthropic
        except ImportError as exc:
            raise RuntimeError("请先安装 Anthropic 依赖：pip install -e '.[anthropic]'") from exc

        if not config.api_key:
            raise RuntimeError("请先设置 ANTHROPIC_API_KEY 环境变量")

        kwargs: dict[str, Any] = {"api_key": config.api_key}
        if config.base_url:
            kwargs["base_url"] = config.base_url

        self.client = anthropic.Anthropic(**kwargs)
        self.config = config
        self.model = config.model

    def generate(
        self,
        messages: Sequence[Message],
        available_tools: Sequence[ToolDefinition],
        tool_choice: ToolChoice = "auto",
    ) -> Message:
        system_prompt, api_messages = _to_anthropic_messages(messages)
        kwargs: dict[str, Any] = {
            "model": self.config.model,
            "max_tokens": self.config.max_tokens,
            "messages": api_messages,
        }
        if system_prompt:
            kwargs["system"] = system_prompt
        if available_tools:
            kwargs["tools"] = [_to_anthropic_tool(tool) for tool in available_tools]
            # Anthropic 协议 tool_choice：传 dict {"type":"tool","name":...} / "any" / "auto"
            # "none" 协议不支持（Anthropic 用 tool disable 表达）
            if tool_choice != "auto":
                kwargs["tool_choice"] = (
                    {"type": "any"} if tool_choice == "any" else tool_choice
                )
        if self.config.enable_model_thinking:
            kwargs["thinking"] = {"type": "adaptive"}

        response = self.client.messages.create(**kwargs)
        msg = _from_anthropic_response(response)

        # 提取 Usage 信息
        if response.usage is not None:
            from tiny_claw.schema.message import Usage

            msg.usage = Usage(
                prompt_tokens=getattr(response.usage, "input_tokens", 0) or 0,
                completion_tokens=getattr(response.usage, "output_tokens", 0) or 0,
            )

        return msg


def _to_anthropic_messages(messages: Sequence[Message]) -> tuple[str, list[dict[str, Any]]]:
    system_parts: list[str] = []
    api_messages: list[dict[str, Any]] = []

    for message in messages:
        if message.role == Role.SYSTEM:
            system_parts.append(message.content)
            continue

        if message.role == Role.USER:
            api_messages.append({"role": "user", "content": message.content})
            continue

        if message.role == Role.TOOL:
            api_messages.append(
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "tool_result",
                            "tool_use_id": message.tool_call_id,
                            "content": message.content,
                        }
                    ],
                }
            )
            continue

        if message.role == Role.ASSISTANT:
            content: list[dict[str, Any]] = []
            if message.content:
                content.append({"type": "text", "text": message.content})
            for call in message.tool_calls:
                content.append({"type": "tool_use", "id": call.id, "name": call.name, "input": call.arguments})
            if content:
                api_messages.append({"role": "assistant", "content": content})

    return "\n".join(system_parts), api_messages


def _to_anthropic_tool(tool: ToolDefinition) -> dict[str, Any]:
    return {
        "name": tool.name,
        "description": tool.description,
        "input_schema": tool.input_schema,
    }


def _from_anthropic_response(response: Any) -> Message:
    content_parts: list[str] = []
    tool_calls: list[ToolCall] = []

    for block in response.content:
        if block.type == "text":
            content_parts.append(block.text)
        elif block.type == "tool_use":
            tool_calls.append(ToolCall(id=block.id, name=block.name, arguments=dict(block.input)))

    return Message(role=Role.ASSISTANT, content="".join(content_parts), tool_calls=tool_calls)

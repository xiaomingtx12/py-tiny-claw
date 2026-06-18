from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from tiny_claw.schema import Message, Role, ToolCall, ToolDefinition

from .base import LLMProvider, ToolChoice
from .config import ProviderConfig


class OpenAICompatibleProvider(LLMProvider):
    def __init__(self, config: ProviderConfig) -> None:
        try:
            from openai import OpenAI
        except ImportError as exc:
            raise RuntimeError("请先安装 OpenAI 兼容依赖：pip install -e '.[openai-compatible]'") from exc

        if not config.api_key:
            if config.provider_name == "千问":
                raise RuntimeError("请先在 .env 中设置 QWEN_API_KEY")
            if config.provider_name == "minimax":
                raise RuntimeError("请先在 .env 中设置 MINIMAX_API_KEY")
            if config.provider_name == "DeepSeek":
                raise RuntimeError("请先在 .env 中设置 DEEPSEEK_API_KEY")
            raise RuntimeError("请先设置 OPENAI_COMPATIBLE_API_KEY 或 ZHIPU_API_KEY 环境变量")

        self.client = OpenAI(api_key=config.api_key, base_url=config.base_url)
        self.config = config
        self.model = config.model

    def generate(
        self,
        messages: Sequence[Message],
        available_tools: Sequence[ToolDefinition],
        tool_choice: ToolChoice = "auto",
    ) -> Message:
        kwargs: dict[str, Any] = {
            "model": self.config.model,
            "messages": _to_openai_messages(messages),
        }
        if available_tools:
            kwargs["tools"] = [_to_openai_tool(tool) for tool in available_tools]
        # tool_choice 仅在传了 tools 时才有效；不传 tools 时 OpenAI SDK 报错
        if available_tools and tool_choice != "auto":
            kwargs["tool_choice"] = tool_choice
        elif not available_tools and tool_choice == "none":
            # 没传 tools 时，强制 tool_choice="none" 不会报错，且能帮某些 Provider
            # 明确"本轮不要调工具"（DeepSeek 在不传 tools 时也会输出 DSML 伪 tool_call）
            kwargs["tool_choice"] = "none"

        response = self.client.chat.completions.create(**kwargs)
        choice = response.choices[0].message
        msg = _from_openai_message(choice)

        # 提取 Usage 信息
        if response.usage is not None:
            from tiny_claw.schema.message import Usage

            msg.usage = Usage(
                prompt_tokens=response.usage.prompt_tokens or 0,
                completion_tokens=response.usage.completion_tokens or 0,
            )

        return msg


def _to_openai_messages(messages: Sequence[Message]) -> list[dict[str, Any]]:
    api_messages: list[dict[str, Any]] = []

    for message in messages:
        if message.role == Role.SYSTEM:
            api_messages.append({"role": "system", "content": message.content})
            continue

        if message.role == Role.USER:
            api_messages.append({"role": "user", "content": message.content})
            continue

        if message.role == Role.TOOL:
            api_messages.append(
                {
                    "role": "tool",
                    "tool_call_id": message.tool_call_id,
                    "content": message.content,
                }
            )
            continue

        if message.role == Role.ASSISTANT:
            api_message: dict[str, Any] = {"role": "assistant", "content": message.content or None}
            if message.tool_calls:
                api_message["tool_calls"] = [
                    {
                        "id": call.id,
                        "type": "function",
                        "function": {
                            "name": call.name,
                            "arguments": _json_arguments(call.arguments),
                        },
                    }
                    for call in message.tool_calls
                ]
            api_messages.append(api_message)

    return api_messages


def _to_openai_tool(tool: ToolDefinition) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": tool.name,
            "description": tool.description,
            "parameters": tool.input_schema,
        },
    }


def _from_openai_message(message: Any) -> Message:
    tool_calls: list[ToolCall] = []
    for call in message.tool_calls or []:
        if call.type == "function":
            tool_calls.append(
                ToolCall(
                    id=call.id,
                    name=call.function.name,
                    arguments=_parse_arguments(call.function.arguments),
                )
            )

    return Message(role=Role.ASSISTANT, content=message.content or "", tool_calls=tool_calls)


def _json_arguments(arguments: dict[str, Any]) -> str:
    import json

    return json.dumps(arguments, ensure_ascii=False)


def _parse_arguments(arguments: str) -> dict[str, Any]:
    import json

    value = json.loads(arguments or "{}")
    if not isinstance(value, dict):
        raise ValueError("工具参数必须是 JSON object")
    return value

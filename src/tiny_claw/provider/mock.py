from __future__ import annotations

from collections.abc import Sequence
from uuid import uuid4

from tiny_claw.schema import Message, Role, ToolCall, ToolDefinition, Usage

from .base import LLMProvider, ToolChoice


def _extract_read_path(content: str) -> str:
    lowered = content.lower()
    for keyword in ("读取", "read", "读"):
        index = lowered.find(keyword)
        if index >= 0:
            return content[index + len(keyword) :].strip() or "README.md"
    return "README.md"


class MockProvider(LLMProvider):
    """确定性 Mock Provider：根据关键词匹配决定工具调用，用于测试。

    每次返回的 Message 都附带模拟的 Usage 数据（~100 input + ~50 output tokens），
    以便 CostTracker 能正常计算成本。
    """

    # 模拟的 Token 消耗：input ~100, output ~50（约等于一次短对话）
    _FAKE_USAGE = Usage(prompt_tokens=100, completion_tokens=50)
    # 显式标注使用 mock 计费档位，便于 CostTracker 在测试环境也能算出非零花费
    model = "mock"

    def generate(
        self,
        messages: Sequence[Message],
        available_tools: Sequence[ToolDefinition],
        tool_choice: ToolChoice = "auto",
    ) -> Message:
        msg = self._generate_impl(messages, available_tools, tool_choice)
        msg.usage = self._FAKE_USAGE
        return msg

    def _generate_impl(
        self,
        messages: Sequence[Message],
        available_tools: Sequence[ToolDefinition],
        tool_choice: ToolChoice = "auto",
    ) -> Message:
        if not messages:
            return Message(role=Role.ASSISTANT, content="MockProvider：无输入消息。")
        last = messages[-1]
        user_message = next((message for message in reversed(messages) if message.role == Role.USER and not message.tool_call_id), last)
        available_names = {tool.name for tool in available_tools}

        if not available_tools:
            if last.role == Role.TOOL:
                return Message(role=Role.ASSISTANT, content="我已经拿到了工具观察结果，下一步应该总结并结束任务。")
            return Message(role=Role.ASSISTANT, content="我会先分析任务目标，再选择合适工具执行。")

        latest_tool_messages = [message for message in reversed(messages) if message.role == Role.TOOL]
        if latest_tool_messages:
            if len(latest_tool_messages) == 1:
                return Message(role=Role.ASSISTANT, content=f"已收到观察结果，最终回答：\n{latest_tool_messages[0].content}")
            combined = "\n---\n".join(m.content for m in reversed(latest_tool_messages))
            return Message(role=Role.ASSISTANT, content=f"已收到观察结果，最终回答：\n{combined}")

        lowered = user_message.content.lower()
        if any(word in lowered for word in ("read", "读取", "读")) and "read_file" in available_names:
            path = _extract_read_path(user_message.content)
            return Message(
                role=Role.ASSISTANT,
                content="我需要读取文件，因此调用 read_file 工具。",
                tool_calls=[
                    ToolCall(id=f"call_{uuid4().hex[:8]}", name="read_file", arguments={"path": path})
                ],
            )

        if any(word in lowered for word in ("write", "写入", "写", "创建")) and "write_file" in available_names:
            return Message(
                role=Role.ASSISTANT,
                content="我需要写入文件，因此调用 write_file 工具。",
                tool_calls=[
                    ToolCall(
                        id=f"call_{uuid4().hex[:8]}",
                        name="write_file",
                        arguments={"path": "output.txt", "content": "mock output"},
                    )
                ],
            )

        if any(word in lowered for word in ("bash", "shell", "命令", "执行", "运行", "run")) and "bash" in available_names:
            return Message(
                role=Role.ASSISTANT,
                content="我需要执行命令，因此调用 bash 工具。",
                tool_calls=[
                    ToolCall(
                        id=f"call_{uuid4().hex[:8]}",
                        name="bash",
                        arguments={"command": "echo hello"},
                    )
                ],
            )

        if any(word in lowered for word in ("edit", "修改", "替换", "replace")) and "edit_file" in available_names:
            return Message(
                role=Role.ASSISTANT,
                content="我需要修改文件，因此调用 edit_file 工具。",
                tool_calls=[
                    ToolCall(
                        id=f"call_{uuid4().hex[:8]}",
                        name="edit_file",
                        arguments={
                            "path": "dummy.txt",
                            "old_text": "old",
                            "new_text": "new",
                        },
                    )
                ],
            )

        if any(word in lowered for word in ("列出所有", "所有文件", "多个文件")) and "read_file" in available_names:
            return Message(
                role=Role.ASSISTANT,
                content="我需要同时读取多个文件以收集信息。",
                tool_calls=[
                    ToolCall(id=f"call_{uuid4().hex[:8]}", name="read_file", arguments={"path": "a.txt"}),
                    ToolCall(id=f"call_{uuid4().hex[:8]}", name="read_file", arguments={"path": "b.txt"}),
                    ToolCall(id=f"call_{uuid4().hex[:8]}", name="read_file", arguments={"path": "c.txt"}),
                ],
            )

        if any(word in lowered for word in ("子智能体", "subagent", "委派", "派出")) and "spawn_subagent" in available_names:
            return Message(
                role=Role.ASSISTANT,
                content="我需要派出子智能体去探索，因此调用 spawn_subagent 工具。",
                tool_calls=[
                    ToolCall(
                        id=f"call_{uuid4().hex[:8]}",
                        name="spawn_subagent",
                        arguments={"task_prompt": "请在工作区中搜索目标文件并返回内容摘要。"},
                    )
                ],
            )

        if "list_dir" in available_names:
            return Message(
                role=Role.ASSISTANT,
                content="我需要查看工作区，因此调用 list_dir 工具。",
                tool_calls=[
                    ToolCall(id=f"call_{uuid4().hex[:8]}", name="list_dir", arguments={"path": "."})
                ],
            )

        return Message(role=Role.ASSISTANT, content="MockProvider 已就绪，无需调用工具。")

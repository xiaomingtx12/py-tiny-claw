from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from tiny_claw.provider import LLMProvider
from tiny_claw.schema import Message, Role
from tiny_claw.thinking import ThinkingStage
from tiny_claw.tools import ToolRegistry


class AgentEngine:
    def __init__(
        self,
        provider: LLMProvider,
        registry: ToolRegistry,
        system_prompt: str,
        work_dir: Path,
        enable_thinking: bool = True,
    ) -> None:
        self.provider = provider
        self.registry = registry
        self.system_prompt = system_prompt
        self.work_dir = work_dir.resolve()
        self.enable_thinking = enable_thinking
        self.thinking_stage = ThinkingStage(provider)

    def run(self, user_prompt: str) -> list[Message]:
        print(f"[引擎] 工作区: {self.work_dir}")
        messages = [
            Message(role=Role.SYSTEM, content=self.system_prompt),
            Message(role=Role.USER, content=user_prompt),
        ]

        turn = 0
        while True:
            turn += 1
            print(f"[引擎] 第 {turn} 轮：开始推理")
            if self.enable_thinking:
                print(f"[引擎] 第 {turn} 轮：Thinking 阶段，暂时移除工具")
                thinking = self.thinking_stage.run(messages)
                if thinking.content:
                    print(f"[思考] {thinking.content}")
                    messages.append(thinking)

            print(f"[引擎] 第 {turn} 轮：Action 阶段，恢复工具")
            response = self.provider.generate(messages, self.registry.get_available_tools())
            messages.append(response)

            if response.content:
                print(f"[助手] {response.content}")

            if not response.tool_calls:
                print(f"[引擎] 第 {turn} 轮：任务完成")
                return messages

            print(f"[引擎] 第 {turn} 轮：并发执行 {len(response.tool_calls)} 个工具调用")
            results: list[Message] = [None] * len(response.tool_calls)  # type: ignore[list-item]

            with ThreadPoolExecutor(max_workers=len(response.tool_calls)) as executor:
                future_to_idx = {
                    executor.submit(self.registry.execute, call): idx
                    for idx, call in enumerate(response.tool_calls)
                }
                for future in future_to_idx:
                    idx = future_to_idx[future]
                    call = response.tool_calls[idx]
                    result = future.result()
                    status = "失败" if result.is_error else "成功"
                    print(f"[工具:{call.name}] {status}，输出 {len(result.output)} 个字符")
                    results[idx] = Message(
                        role=Role.TOOL,
                        content=result.output,
                        tool_call_id=result.tool_call_id,
                    )

            for obs in results:
                messages.append(obs)

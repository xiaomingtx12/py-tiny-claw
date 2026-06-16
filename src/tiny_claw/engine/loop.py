from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from tiny_claw.context import PromptComposer
from tiny_claw.provider import LLMProvider
from tiny_claw.schema import Message, Role
from tiny_claw.thinking import ThinkingStage
from tiny_claw.tools import ToolRegistry

from tiny_claw.reporter import Reporter, TerminalReporter


class AgentEngine:
    def __init__(
        self,
        provider: LLMProvider,
        registry: ToolRegistry,
        composer: PromptComposer,
        work_dir: Path,
        enable_thinking: bool = True,
    ) -> None:
        self.provider = provider
        self.registry = registry
        self.composer = composer
        self.work_dir = work_dir.resolve()
        self.enable_thinking = enable_thinking
        self.thinking_stage = ThinkingStage(provider)

    def run(self, user_prompt: str, reporter: Reporter | None = None) -> list[Message]:
        if reporter is None:
            reporter = TerminalReporter()

        print(f"[引擎] 工作区: {self.work_dir}")
        system_msg = self.composer.build()
        messages = [
            system_msg,
            Message(role=Role.USER, content=user_prompt),
        ]

        turn = 0
        while True:
            turn += 1
            print(f"[引擎] 第 {turn} 轮：开始推理")
            if self.enable_thinking:
                print(f"[引擎] 第 {turn} 轮：Thinking 阶段，暂时移除工具")
                reporter.on_thinking()
                thinking = self.thinking_stage.run(messages)
                if thinking.content:
                    print(f"[思考] {thinking.content}")
                    messages.append(thinking)

            print(f"[引擎] 第 {turn} 轮：Action 阶段，恢复工具")
            response = self.provider.generate(messages, self.registry.get_available_tools())
            messages.append(response)

            if response.content:
                if not response.tool_calls:
                    print(f"[回答] {response.content}")
                    reporter.on_message(response.content)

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
                    reporter.on_tool_call(call.name, call.arguments)
                    result = future.result()
                    reporter.on_tool_result(call.name, result.output, result.is_error)
                    results[idx] = Message(
                        role=Role.TOOL,
                        content=result.output,
                        tool_call_id=result.tool_call_id,
                    )

            for obs in results:
                messages.append(obs)

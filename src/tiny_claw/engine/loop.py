from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from tiny_claw.context import Compactor, PromptComposer, RecoveryManager
from tiny_claw.session import Session
from tiny_claw.provider import LLMProvider
from tiny_claw.schema import Message, Role
from tiny_claw.thinking import ThinkingStage
from tiny_claw.tools import ToolRegistry

from tiny_claw.reporter import Reporter, TerminalReporter

from .reminder import ReminderInjector


class AgentEngine:
    def __init__(
        self,
        provider: LLMProvider,
        registry: ToolRegistry,
        enable_thinking: bool = True,
        compactor: Compactor | None = None,
        plan_mode: bool = False,
        recovery: RecoveryManager | None = None,
        reminder: ReminderInjector | None = None,
    ) -> None:
        """注意：Engine 不再持有 work_dir 和 composer，这些现在跟随 Session。

        Engine 现在是纯执行器，无状态。同一个 Engine 可以并发处理多个 Session。

        `compactor` 为可选参数；传入后会在每轮调用 Provider 之前对 context_history
        做阶梯降级压缩（参考 docs/16-context-compaction.md），防止超长上下文撑爆 API。

        `plan_mode` 为可选参数；传入 True 后会在 System Prompt 中注入"长程任务与
        状态外部化强制规范"段（参考 docs/17-plan-mode.md），引导模型使用 PLAN.md /
        TODO.md 维护长程记忆与断点续传。

        `recovery` 为可选参数；传入后会在工具执行报错时给 ToolResult 追加"系统
        救援指南"（参考 docs/18-error-recovery.md），让大模型不再机械面对原始堆栈。
        默认自动创建一个 RecoveryManager，开箱即用。

        `reminder` 为可选参数；传入后会在连续失败 N 次时向 Session 追加 [SYSTEM
        REMINDER 警告] User 消息（参考 docs/19-system-reminders.md），利用近因
        偏差打断死循环。默认自动创建一个 ReminderInjector。
        """
        self.provider = provider
        self.registry = registry
        self.enable_thinking = enable_thinking
        self.thinking_stage = ThinkingStage(provider)
        self.compactor = compactor
        self.plan_mode = plan_mode
        self.recovery = recovery if recovery is not None else RecoveryManager()
        self.reminder = reminder if reminder is not None else ReminderInjector()

    def _protect(self, context_history: list[Message]) -> list[Message]:
        """在送进 Provider 之前对 context_history 做压缩（如果配置了 compactor）。"""
        if self.compactor is None:
            return context_history
        return self.compactor.compact(context_history)

    def run_once(
        self,
        session: Session,
        reporter: Reporter | None = None,
        working_memory_limit: int = 6,
    ) -> None:
        """执行一轮对话：从当前 Session 恢复记忆，进行 ReAct 循环，直到任务完成。

        注意：用户输入应该在调用 run_once 之前，通过 session.append() 先添加到历史中。
        这样设计可以支持：
        - 连续多轮对话：append 用户输入 → run_once → 重复
        - 断点恢复：从历史中继续执行
        - 并发场景：多个线程操作不同的 session
        """
        if reporter is None:
            reporter = TerminalReporter()

        print(f"[引擎] 唤醒会话 [{session.session_id}]，工作区: {session.work_dir}")

        # 每轮动态组装 System Prompt：工作区规范可能随时变化
        # plan_mode 状态由 Engine 在构造时确定；turn 级别不切换
        composer = PromptComposer(session.work_dir, plan_mode=self.plan_mode)
        system_msg = composer.build()

        turn = 0
        while True:
            turn += 1
            print(f"[引擎] 第 {turn} 轮：开始推理")

            # 【关键】每次都从 Session 重新获取 Working Memory
            # 这样上一轮 append 进来的消息会自动进入下一轮
            working_memory = session.get_working_memory(working_memory_limit)

            context_history: list[Message] = [system_msg]
            context_history.extend(working_memory)

            # ============= Phase 1: Thinking =============
            if self.enable_thinking:
                print(f"[引擎] 第 {turn} 轮：Thinking 阶段，暂时移除工具")
                reporter.on_thinking()
                protected_for_thinking = self._protect(context_history)
                try:
                    thinking = self.thinking_stage.run(protected_for_thinking)
                except Exception as exc:
                    # Provider 抛错：把异常当作"系统级工具失败"反馈给模型，
                    # 让下一轮能继续（而不是整个进程崩溃）
                    print(f"[引擎] 第 {turn} 轮：Thinking 阶段异常 {type(exc).__name__}: {exc}")
                    session.append(
                        Message(
                            role=Role.SYSTEM,
                            content=f"[系统告警] Thinking 阶段失败：{type(exc).__name__}: {exc}。"
                                    f"请重试或调整策略继续。",
                        )
                    )
                    continue
                if thinking.content:
                    print(f"[思考] {thinking.content}")
                    if thinking.planned_tool_calls:
                        plan_names = [tc.name for tc in thinking.planned_tool_calls]
                        print(
                            f"[思考→规划] 提取到 {len(thinking.planned_tool_calls)} 个"
                            f" 计划工具调用: {plan_names}"
                        )
                    # 思考结果持久化到 Session（供后续轮次的历史记忆 + 审计）。
                    # 不加入 context_history：DeepSeek / Qwen 在 tool_choice="none" 下
                    # 会直接生成"回答风格"内容（第一人称），不只输出规划。喂回 Action 会
                    # 让 Action 模型把 thinking 当作"上一轮 Assistant 已发消息"，
                    # 重复生成同款第一人称内容（自问自答）。
                    # 规划信号通过 Message.planned_tool_calls 结构化字段单独传递（plan hint 注入）。
                    session.append(thinking)

            # ============= Phase 2: Action =============
            print(f"[引擎] 第 {turn} 轮：Action 阶段，恢复工具")
            available_tools = self.registry.get_available_tools()

            # 把 thinking 阶段提取的 planned_tool_calls 转成一条 system 提示，
            # 注入到 Action 阶段 LLM 输入里——让模型以结构化方式看到规划信号。
            # 注意：thinking.content（自然语言推理/自述）不喂 Action，避免第一人称污染。
            action_context = list(context_history)
            if self.enable_thinking and thinking.planned_tool_calls:
                plan_hint = _format_plan_hint(thinking.planned_tool_calls)
                action_context.append(
                    Message(role=Role.SYSTEM, content=plan_hint)
                )

            protected_for_action = self._protect(action_context)
            try:
                response = self.provider.generate(protected_for_action, available_tools)
            except Exception as exc:
                # Action 阶段失败：同上，写一条 system 消息让模型能继续
                print(f"[引擎] 第 {turn} 轮：Action 阶段异常 {type(exc).__name__}: {exc}")
                session.append(
                    Message(
                        role=Role.SYSTEM,
                        content=f"[系统告警] Action 阶段失败：{type(exc).__name__}: {exc}。"
                                f"可能是协议不兼容 / 上游 Provider 错误 / 网络问题。"
                                f"请调整请求参数（如拆开 tool_calls、减少消息长度）后重试。",
                    )
                )
                continue

            # Action 结果持久化到 Session（下一轮通过 working_memory 自动拉取）
            # 注意：不需要再 append 到本轮 context_history——下轮重新构造时会从 Session 拉
            session.append(response)

            if response.content:
                # 只在没有工具调用（最终回答）时推送给用户
                if not response.tool_calls:
                    print(f"[回答] {response.content}")
                    reporter.on_message(response.content)

            if not response.tool_calls:
                print(f"[引擎] 第 {turn} 轮：任务完成")
                return

            # ============= 并发执行工具 =============
            print(f"[引擎] 第 {turn} 轮：并发执行 {len(response.tool_calls)} 个工具调用")
            results: list[Message] = [None] * len(response.tool_calls)  # type: ignore[list-item]

            # 记录"最后一个"被处理的工具调用 + 它的执行结果，供 ReminderInjector 判定。
            # 简化设计：并发场景下仅以第一个被 future 解析到的 call+result 为判定依据。
            # 用 mutable container 避免线程间共享裸变量的麻烦。
            last_state: list[tuple] = [None]  # type: ignore[type-arg]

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

                    # 【Error Recovery 拦截点】
                    # 工具执行失败时，把原始错误经 RecoveryManager 增强为"系统救援指南"，
                    # 让大模型在看到堆栈的同时也看到明确的下一步行动建议。
                    final_output = result.output
                    if result.is_error:
                        final_output = self.recovery.analyze_and_inject(
                            call.name, result.output
                        )

                    reporter.on_tool_result(call.name, final_output, result.is_error)
                    results[idx] = Message(
                        role=Role.TOOL,  # Schema 直接用 role=tool 表达 tool result（不经 Provider 翻译）
                        content=final_output,
                        tool_call_id=result.tool_call_id,
                    )

                    # 记录第一个被处理的 call+result
                    if last_state[0] is None:
                        last_state[0] = (call, result)

            # 工具执行结果全部持久化到 Session，下一轮循环时会被取出来
            for obs in results:
                session.append(obs)

            # 【System Reminders 拦截点】
            # 在本轮工具结果写完之后、调下一轮 Provider 之前，检测是否有死循环倾向。
            # 如果命中阈值，追加一条 [SYSTEM REMINDER 警告] 的 User 消息到 Session 末尾，
            # 让下一轮调用 Provider 时它能"近因地"看到这条打断指令。
            if last_state[0] is not None:
                last_call, last_result = last_state[0]
                reminder_msg = self.reminder.check_and_inject(
                    last_call.name,
                    dict(last_call.arguments or {}),
                    last_result.is_error,
                )
                if reminder_msg is not None:
                    print(f"[引擎] 第 {turn} 轮：触发死循环干预，注入 SYSTEM REMINDER")
                    session.append(reminder_msg)

    def run(
        self,
        user_prompt: str,
        reporter: Reporter | None = None,
        work_dir: Path | None = None,
    ) -> None:
        """向后兼容的一次性接口：创建临时 Session 并运行。

        对于简单的 CLI 场景，可以继续用这个接口，不需要手动管理 Session。
        """
        if work_dir is None:
            work_dir = Path.cwd()

        # 创建一次性匿名 Session
        session = Session(session_id="__anonymous__", work_dir=work_dir)
        session.append(Message(role=Role.USER, content=user_prompt))
        self.run_once(session, reporter=reporter)


def _format_plan_hint(plans: list) -> str:
    """把 planned_tool_calls 渲染成一段 system 提示，让 Action 阶段 LLM 看到规划。

    格式：
    [系统提示] Thinking 阶段规划的工具调用（仅供参考，Action 阶段可重新决策）：
    - bash({"command": "rm hello.py"})
    - read_file({"path": "README.md"})
    """
    import json

    lines = [
        "[系统提示] Thinking 阶段规划的工具调用（仅供参考，Action 阶段可重新决策）："
    ]
    for tc in plans:
        args_str = json.dumps(dict(tc.arguments or {}), ensure_ascii=False)
        lines.append(f"- {tc.name}({args_str})")
    return "\n".join(lines)

# py-tiny-claw 全局执行流程

> **本文无章节编号**。它是一份"系统入门 + 索引"：从全局视角梳理一次完整的 Agent 推理循环，告诉你每个模块在哪一环起什么作用。
>
> 具体的章节文档请见 [README.md](README.md) 目录。

## 一次完整执行：从用户在终端敲下回车，到 Agent 输出最终回答

下图给出**最简 happy path**（中间所有"防御/审计"层都 ALLOW + 工具成功执行）：

```text
[用户在终端]  python main.py --prompt "列出文件" --dir .
       │
       ▼
┌──────────────────────────────────────────────────────────────────┐
│  CLI 启动（一次性装配）                                            │
│  ──────────────────────────────────────────────────────           │
│  ① load_project_env()           加载 .env / 项目 pyproject.toml    │
│  ② set_permissions_config()     探测 .claw/permissions.yaml        │
│  ③ StdinHumanChannel()          启动后台 stdin 监听线程           │
│  ④ build_default_chain()        MiddlewareChain.use(is_dangerous)  │
│  ⑤ registry.set_middleware_chain(chain)                           │
│  ⑥ engine = AgentEngine(...)                                      │
│  ⑦ engine.run(prompt)          ↓                                  │
│       └─ engine.run_once(Session, reporter=TerminalReporter())    │
└──────────────────────────────────────────────────────────────────┘
       │
       ▼
┌──────────────────────────────────────────────────────────────────┐
│  Engine.run_once  ── while True（一个 Turn 一次循环）              │
│  ──────────────────────────────────────────────────────           │
│                                                                      │
│  ① system_msg = PromptComposer.build()                             │
│       注入：极简内核 + [可选 Plan Mode 规则] + CLAW.md + Skills   │
│                                                                      │
│  ② working_memory = session.get_working_memory(6)                   │
│       从 Session._history 取最近 6 条消息（orphan ToolResult 自动丢）│
│                                                                      │
│  ③ context_history = [system_msg, *working_memory]                │
│                                                                      │
│  ④ protected = self._protect(context_history)                      │
│       Compactor 阶梯降级（远期 Masking + 短期 Head-Tail Truncation）│
│                                                                      │
│  ⑤ Phase 1: Thinking（可关）                                       │
│       thinking = provider.generate(protected, available_tools=[])  │
│       session.append(thinking)                                      │
│                                                                      │
│  ⑥ Phase 2: Action                                                 │
│       response = provider.generate(protected, available_tools)      │
│       session.append(response)                                      │
│       if not response.tool_calls: break  ── 任务完成                │
│                                                                      │
│  ⑦ 并发执行工具：                                                    │
│       with ThreadPoolExecutor() as ex:                            │
│           futures = [ex.submit(registry.execute, call)              │
│                      for call in response.tool_calls]               │
│           for future in futures:                                   │
│               result = future.result()                             │
│               ↓                                                      │
│               【见下一节：Registry.execute 细节】                    │
│                                                                      │
│  ⑧ 工具结果回填 + 后处理：                                          │
│       for obs in results:                                           │
│           final_output = recovery.analyze_and_inject(...)  ← 错误救援│
│           reporter.on_tool_result(...)                             │
│           session.append(Message(role=USER, content=final_output))  │
│                                                                      │
│  ⑨ ReminderInjector.check_and_inject()                             │
│       同指纹连续失败 ≥ 3 → session 追加 [SYSTEM REMINDER 警告]       │
│                                                                      │
│  ⑩ 回到 ① 开始下一轮                                                │
└──────────────────────────────────────────────────────────────────┘
       │
       ▼  每次 ToolCall 都走 Registry.execute（含 Middleware）
       │
┌──────────────────────────────────────────────────────────────────┐
│  Registry.execute(call)  ── 工具执行前的最后一道闸门              │
│  ──────────────────────────────────────────────────────           │
│                                                                      │
│  ① 路由查找：tool = self._tools[call.name]                         │
│       未注册 → ToolResult(is_error=True, "工具未注册")            │
│                                                                      │
│  ② 【Middleware 链】 if self._middleware_chain:                     │
│       decision = chain.evaluate(call, GlobalApprovalMgr)            │
│       for mw in self._middlewares:                                  │
│         action = mw(call)  → is_dangerous_command(...)            │
│         ├─ ALLOW → 继续下一个 MW                                    │
│         ├─ DENY → return MiddlewareDecision(DENY, reason)          │
│         └─ ASK  → ApprovalManager.wait_for_approval(call)  ◀─ 阻塞  │
│                    ├─ channel.send_approval_request(...)           │
│                    ├─ event.wait(timeout=300)                        │
│                    │   ... 飞书 WS 事件 / CLI stdin 收到 approve ... │
│                    │       └─ ApprovalManager.resolve(taskID, ...)  │
│                    │       └─ event.set() 唤醒                       │
│                    └─ return (allowed, reason)                      │
│       if decision.action == DENY:                                  │
│         return ToolResult(is_error=True, "执行被系统拦截：...")    │
│                                                                      │
│  ③ 真正执行工具                                                     │
│       try:                                                          │
│         output = tool.execute(call.arguments)                       │
│       except Exception as exc:                                     │
│         return ToolResult(is_error=True, f"执行 {name} 时出错：...")│
│       return ToolResult(output=output)                              │
└──────────────────────────────────────────────────────────────────┘
       │
       ▼  完整执行后
[Engine] 打印 [回答] + [助手] 文本
[终端]   用户看到最终回复
```

## 模块归属速查表

按"职责"分类，每个模块只关心自己那一件事：

| 模块 | 职责 | 在哪一环介入 |
|------|------|------------|
| `tiny_claw.cli` | 启动入口 + 装配 | 一次性 |
| `tiny_claw.config` | 加载 .env | 一次性 |
| `tiny_claw.context.PromptComposer` | 拼装 System Prompt | ① Engine.run_once |
| `tiny_claw.context.Compactor` | 阶梯降级压缩 | ④ Engine._protect |
| `tiny_claw.context.RecoveryManager` | 错误追加救援指南 | ⑧ 后处理 |
| `tiny_claw.engine.AgentEngine` | ReAct 主循环 | 整套 |
| `tiny_claw.engine.ReminderInjector` | 死循环检测 + 提醒 | ⑨ 后处理 |
| `tiny_claw.thinking.ThinkingStage` | Thinking 阶段包装（含 DSML 后处理）| ⑤ Engine.run_once |
| `tiny_claw.thinking.dsml` | DSML 提取 / 清洗（伪 tool_call → 结构化）| ⑤ ThinkingStage 后处理 |
| `tiny_claw.provider` | LLM API 适配（`tool_choice` 透传）| ⑤⑥ provider.generate |
| `tiny_claw.tools.ToolRegistry` | 工具路由 + Middleware 钩子 | ⑦ 并发执行 |
| `tiny_claw.tools.*Tool` | 具体工具实现（bash/read_file/...）| ③ Registry.execute 末尾 |
| `tiny_claw.human_in_the_loop.MiddlewareChain` | 责任链模式判定 | ② Registry.execute |
| `tiny_claw.human_in_the_loop.PermissionsConfig` | 危险命令规则匹配 | MW 内部 |
| `tiny_claw.human_in_the_loop.ApprovalManager` | 异步审批 Event 编排 | MW 触发 ask |
| `tiny_claw.human_in_the_loop.HumanChannel` | 人类双向通信抽象 | ask 期间发请求 |
| `tiny_claw.schema` | 跨子模块共享的协议（Message/Role/PermissionAction）| 全局 |
| `tiny_claw.session.Session` | 会话历史 + 线程安全 | ①②⑥⑧ |
| `tiny_claw.reporter.Reporter` | 单向事件流（on_thinking / on_tool_call / ...）| ⑤⑥⑧ |

## 关键不变量（看代码时的"路标"）

1. **`Session._history` 是单一真相源**
   - 写入：`session.append(msg)` 在多个地方都调（Engine thinking / response / tool result）
   - 读取：`session.get_working_memory(6)` 喂给 Provider
   - 任何想"看 Agent 怎么走到这一步"的入口都从这里看

2. **`ToolResult` 是工具的返回值包装**
   - `is_error=True` → 模型看到的"工具失败"（无论是被拒绝 / 真实异常 / Middleware 拦）
   - `is_error=False` → 模型看到的"工具成功"
   - 模型不知道这三者的区别——它只读 `content` 文本

3. **`Message.content` 永远是字符串**
   - 不分 type（无 system / user / assistant / tool 区分字段）
   - 区分靠 `role` 字段 + `tool_calls`（assistant 才有） / `tool_call_id`（tool 才有）

4. **Middleware 只看 `ToolCall`，看不到模型**
   - 它不知道模型为什么生成这个 ToolCall
   - 它不知道上下文历史（除非自己读 `permissions.py`）
   - 它只能基于 `(name, arguments)` 做判定

5. **Provider 是可替换的**
   - `MockProvider` / `AnthropicProvider` / `OpenAICompatibleProvider` / `Qwen` 共享同一接口
   - 测试时全部用 `MockProvider`（不依赖 API Key）

6. **Engine 是无状态的**
   - 同一个 Engine 实例可以并发处理多个 Session
   - 状态全部在 `Session` 里

## 章节文档索引

按"先后顺序"列出，每个章节的文档在 `docs/` 下，命名格式 `NN-topic.md`：

| 章节 | 文档 | 关注模块 |
|------|------|---------|
| 1-2 | [01-02-agent-loop.md](01-02-agent-loop.md) | `engine.AgentEngine` / `session` |
| 3 | [05-thinking.md](05-thinking.md) | `thinking` / Provider |
| 4 | [06-provider.md](06-provider.md) | `provider` |
| 5-8 | [07-tool-registry.md](07-tool-registry.md) / [08-tool-write-bash.md](08-tool-write-bash.md) | `tools` |
| 9-10 | [12-reporter-feishu.md](12-reporter-feishu.md) / [13-prompt-composer.md](13-prompt-composer.md) | `reporter` / `context.PromptComposer` |
| 11 | [15-session-management.md](15-session-management.md) | `session` |
| 12 | [16-context-compaction.md](16-context-compaction.md) | `context.Compactor` |
| 13 | [17-plan-mode.md](17-plan-mode.md) | `context.PromptComposer` (plan_mode 开关) |
| 14 | [18-error-recovery.md](18-error-recovery.md) | `context.RecoveryManager` |
| 15 | [19-system-reminders.md](19-system-reminders.md) | `engine.ReminderInjector` |
| 16 | [20-middleware-approval.md](20-middleware-approval.md) | `human_in_the_loop.*` / `tools.registry` |
| 16 拓展 | [21-permissions-yaml.md](21-permissions-yaml.md) | `human_in_the_loop.PermissionsConfig` |

## 新增功能时的"插入点"对照表

| 想做的事 | 改哪？ | 参考 |
|---------|-------|------|
| 接入新模型（Mistral / Cohere）| `tiny_claw/provider/` 新增文件 + `provider/__init__.py` 导出 | [06-provider.md](06-provider.md) |
| 加新工具（grep / curl）| `tiny_claw/tools/<name>.py` + 在 CLI 注册 | [07-tool-registry.md](07-tool-registry.md) |
| 加新防御层（限流 / PII 检测）| `tiny_claw/human_in_the_loop/defaults.py` 加新 MW | [20-middleware-approval.md](20-middleware-approval.md) "Middleware 扩展点"小节 |
| 修改危险命令规则 | 改 `<work_dir>/.claw/permissions.yaml` | [21-permissions-yaml.md](21-permissions-yaml.md) |
| 加新 System Prompt 指令 | 改 `context/composer.py` 拼装逻辑 | [13-prompt-composer.md](13-prompt-composer.md) |
| 接入新人类通道（钉钉 / Web UI）| `human_in_the_loop/human_channel.py` 新增实现 | [20-middleware-approval.md](20-middleware-approval.md) "飞书场景说明"小节 |
| 改审批超时 / 增加多审批并发 | `human_in_the_loop/approval.py` + `human_in_the_loop/middleware.py` | [20-middleware-approval.md](20-middleware-approval.md) "局限性与演进方向"小节 |

## 一句话原则

> **"Agent 走错方向时谁纠正它？"**
>
> - **System Prompt** 提醒（治本但容易被近因偏差淹没）
> - **Middleware** 物理拦截（治标的物理闸门）
> - **Error Recovery** 错误后自纠（治标的反射）
> - **System Reminders** 死循环时唤醒（治标的当头棒喝）
> - **Human Channel** 关键决策兜底（治本的人类兜底）
>
> 五层防线层层递进，没有一层是万能的——这是 Harness Engineering 的核心。

# py-tiny-claw Harness 架构分析

> 使用 `harness-analysis-prompt.md` 框架对本项目进行自我分析，形成可对照、可迭代的架构基线。
> 分析对象：`src/tiny_claw/` 全量源码（约 4900 行，不含 TUI 层）。

## 概述

py-tiny-claw 是一个教学级 Python Agent Harness 实现。它的设计哲学是：**不替大模型思考，只给它构建一套严格的物理运行环境**。项目刻意保持极简——5 个工具、单一 Provider 抽象、无框架依赖——以此清晰展示 Harness 的核心机理，而非提供一个生产级产品。

---

## 架构总览

```
┌──────────────────────────────────────────────────────────┐
│  Entry Layer: CLI (cli.py) / TUI (tui/) / Feishu Bot     │
└─────────────────────────┬────────────────────────────────┘
                          │ 组装 + 启动
┌─────────────────────────▼────────────────────────────────┐
│  Engine Layer (无状态)                                     │
│  ┌──────────────┐  ┌──────────────┐  ┌────────────────┐ │
│  │ AgentEngine   │  │ Reminder     │  │ ThinkingStage  │ │
│  │ (Main Loop)   │  │ Injector     │  │ (Phase 1)      │ │
│  └──────┬───────┘  └──────────────┘  └────────────────┘ │
│         │                                                  │
│  ┌──────▼─────────────────────────────────────────────┐  │
│  │ Context Engineering: Composer → Compactor → Recovery│  │
│  └───────────────────────────────────────────────────┘  │
└─────────────────────────┬────────────────────────────────┘
                          │
┌─────────────────────────▼────────────────────────────────┐
│  Action Layer                                             │
│  ┌──────────────┐  ┌────────────────┐  ┌──────────────┐ │
│  │ ToolRegistry  │  │ MiddlewareChain │  │ ApprovalMgr  │ │
│  └──────┬───────┘  └────────────────┘  └──────────────┘ │
│         │                                                  │
│  ┌──────▼─────────────────────────────────────────────┐  │
│  │ read_file | list_dir | write_file | edit_file | bash│  │
│  │ + read_skill | subagent                            │  │
│  └───────────────────────────────────────────────────┘  │
└─────────────────────────┬────────────────────────────────┘
                          │
┌─────────────────────────▼────────────────────────────────┐
│  Protocol Layer: schema/ (Message, ToolCall, ToolResult,  │
│                  ToolDefinition, Usage, Permission)       │
└─────────────────────────┬────────────────────────────────┘
                          │
┌─────────────────────────▼────────────────────────────────┐
│  Provider Layer (可替换): LLMProvider.generate()          │
│  Anthropic | OpenAI Compatible | Qwen | DeepSeek | Mock   │
└──────────────────────────────────────────────────────────┘
```

---

## 1. 主循环（Main Loop）

### 设计选择

- **入口**：`engine/loop.py` → `AgentEngine.run_once(session, reporter)`
- **循环结构**：内部 `while True` ReAct 循环，终止条件是模型不再返回 `tool_calls`（纯文本回复 = 任务完成）
- **两阶段分离**：Thinking → Action 串行执行，Thinking 阶段强制 `tool_choice="none"`，Action 阶段恢复 `tool_choice="auto"`
- **并发工具执行**：当模型一次返回多个 ToolCall 时，用 `ThreadPoolExecutor` 并发执行

### 关键代码路径

```
run_once()
  → _run_once_impl()
    → composer.build()           # 每轮重建 System Prompt
    → while True:
        → session.get_working_memory()   # 从 Session 拉最近 N 条
        → _protect(context_history)      # 可选压缩
        → ThinkingStage.run()            # Phase 1: 规划
        → provider.generate()            # Phase 2: 行动
        → ThreadPoolExecutor → registry.execute()  # 并发执行工具
        → recovery.analyze_and_inject()  # 错误增强
        → reminder.check_and_inject()    # 死循环检测
```

另有 `run_sub()` 为 Subagent 提供受限循环：只读工具、最大 10 轮、独立根 Span。

### 权衡与约束

- **无状态 Engine**：Engine 本身不持有会话状态，所有历史和成本数据存在 Session 中。这天然支持同一 Engine 并发处理多个 Session，但代价是每轮必须从 Session 重新拉取 working memory。
- **Thinking 阶段异常不崩溃**：将异常转化为 `[系统告警]` 消息追加到 Session，让下一轮继续。牺牲了即时反馈，换取了鲁棒性。
- **子 Agent 无 Session**：`run_sub()` 不创建 Session，用完即弃。简化了生命周期管理，但无法追溯子 Agent 的完整历史。

---

## 2. 状态管理（State Management）

### 设计选择

- **Session 是唯一状态持有者**（`session/session.py`）：`_history: list[Message]` 存全部对话历史，线程安全（`RLock` 保护）
- **Engine 零状态**：不持有 `_history`，不持有 `work_dir`，不持有 `composer`——这些全部跟随 Session
- **成本数据也存在 Session**：`total_prompt_tokens`、`total_completion_tokens`、`total_cost_cny` 三个字段由外部 `CostTracker` 调用 `record_usage()` 累加
- **全局 SessionManager 单例**：`GlobalSessionMgr` 支持按 `session_id` 获取或创建，天然支持多会话隔离

### 关键代码路径

- `Session.append()` — 线程安全追加，同时更新 `updated_at`
- `Session.get_working_memory(limit)` — 从末尾截取最近 N 条，并自动剥离"孤儿 ToolResult"（没有对应 ToolCall 的工具响应），避免 API 400 错误
- `Session.record_usage()` — 累加 Token 计数，供 CostTracker 调用

### 权衡与约束

- **纯内存状态**：Session 不持久化到磁盘（代码中有 `# 持久化预留点` 注释）。重启即丢失。教学目的足够，生产环境需要补 JSONL 持久化。
- **孤儿 ToolResult 剥离**：`get_working_memory()` 在截断时，如果首条消息是带 `tool_call_id` 的 ToolResult，会连续丢弃直到遇到非 ToolResult 消息。这是一个精巧的边界处理，但假设了 ToolCall 和 ToolResult 的相对顺序不被破坏。
- **cost 字段不原子**：`record_usage()` 用 `RLock` 保护，但 cost 字段本身是普通 `int/float`，Python 的 GIL 在 CPython 下保证了原子性，但严格意义上不是跨实现安全的。

---

## 3. 上下文工程（Context Engineering）

### 设计选择

三个独立模块各司其职：

| 模块 | 职责 | 文件 |
|------|------|------|
| `PromptComposer` | 每轮重建 System Prompt | `context/composer.py` |
| `Compactor` | 阶梯降级压缩 | `context/compactor.py` |
| `RecoveryManager` | 工具失败时注入救援指南 | `context/recovery.py` |
| `ReminderInjector` | 死循环检测时注入系统提醒 | `engine/reminder.py` |

**PromptComposer 组装优先级：**

1. 核心身份（固定文本）
2. Plan Mode 规则（可选，`plan_mode=True` 时注入"状态外部化强制规范"）
3. CLAW.md 项目配置（从 `work_dir/CLAW.md` 读取）
4. 技能元数据（SkillLoader，渐进式暴露：只注入 name + description，按需加载完整内容）

**Compactor 阶梯压缩策略：**

| 历史位置 | 策略 | 阈值 |
|---------|------|------|
| System Prompt | 不压缩 | — |
| 远期 ToolResult（>200 字符）| 全量掩码：`[已省略 N 字]` | `_MASK_THRESHOLD=200` |
| 远期 Assistant 长文（>200 字符）| 折叠：`[早期的推理思考过程已折叠]` | `_MASK_THRESHOLD=200` |
| 近期 ToolResult（>1000 字符）| 掐头去尾：保留首尾各 500 字符 | `_TRUNCATE_THRESHOLD=1000` |
| ToolCall 结构 | 不压缩 | — |

### 关键代码路径

- `Compactor.compact(msgs)` — 判断是否超水位线（`max_chars=8000`），未超直接返回副本；超过则按 `retain_last_msgs=6` 划分远期/近期，分层处理
- `Compactor.estimate_length()` — 粗略估算总字符长度（content + tool_calls 名称/参数）

### 权衡与约束

- **System Prompt 每轮重建**：不缓存，因为 CLAW.md 和技能可能随时变化。代价是每轮有 IO 开销，但文件通常很小。
- **压缩是字符级而非 Token 级**：用字符长度近似 Token 数，误差可达 2-3 倍（中文字符 vs 英文字符 vs Token）。教学项目可以接受，生产环境需要用 tokenizer。
- **保护 ToolCall 结构**：`deepcopy` 后的 Message，只修改 `content`，不碰 `tool_calls` 和 `tool_call_id`。这是正确的——模型需要知道"我之前调了什么"。
- **RecoveryManager** 使用关键词匹配（如"bash"、"FileNotFoundError"）注入结构化救援提示，而非把原始堆栈直接丢给模型。

---

## 4. Provider 抽象（LLM Adapter）

### 设计选择

- **单一抽象方法**：`LLMProvider.generate(messages, available_tools, tool_choice) -> Message`（`provider/base.py`）
- **延迟导入**：`anthropic_provider.py` 和 `openai_compatible.py` 只在实际使用时才 `import anthropic` / `import openai`，避免未安装 SDK 时报错
- **Mock 默认**：`MockProvider` 是测试默认，不依赖 API Key
- **Thinking 阶段分离**：通过 `tool_choice="none"` 强制模型不调工具，实现规划与行动的解耦

### 支持的 Provider

| Provider | 文件 | 依赖管理 |
|---------|------|---------|
| Anthropic | `anthropic_provider.py` | `pip install -e ".[anthropic]"` |
| OpenAI Compatible | `openai_compatible.py` | `pip install -e ".[openai-compatible]"` |
| Qwen | `openai_compatible.py`（复用） | 同上 |
| DeepSeek | `openai_compatible.py`（复用） | 同上 |
| Mock | `mock.py` | 无额外依赖 |

### 权衡与约束

- **Qwen/DeepSeek 复用 OpenAI Compatible**：减少了代码量，但依赖于这些模型的 API 与 OpenAI 兼容。一旦有差异（如 DeepSeek 的 thinking 字段），需要在适配层特殊处理。
- **返回值统一为 `Message`**：模型特有的字段（如 Claude 的 `tool_use` vs OpenAI 的 `tool_calls`）在 Provider 内部转译，上层代码无感知。
- **不支持流式输出**：`generate()` 是同步阻塞调用。TUI 层需要等待完整响应后才能展示。
- **`model` 属性暴露在基类**：CostTracker 通过 `provider.model` 读取计费 key，避免了额外配置传递。

---

## 5. 工具系统（Tool System）

### 设计选择

**极简哲学：7 个工具覆盖全部能力**

| 工具 | 能力类型 | 文件 |
|------|---------|------|
| `read_file` | 感知（只读）| `tools/read_file.py` |
| `list_dir` | 感知（只读）| `tools/list_dir.py` |
| `write_file` | 行动（写入）| `tools/write_file.py` |
| `edit_file` | 行动（写入）| `tools/edit_file.py` |
| `bash` | 行动（万能）| `tools/bash.py` |
| `read_skill` | 感知（只读）| `tools/read_skill.py` |
| `subagent` | 行动（编排）| `tools/subagent.py` |

**注册机制**：`ToolRegistry.register(tool)` — 手动注册，每个工具是 `BaseTool` 子类。

**执行流程**（`registry.py`）：
1. 路由查找：`_tools.get(call.name)`
2. Middleware 链判定：`middleware_chain.evaluate(call, approval_manager)`
3. 执行底层工具：`tool.execute(arguments)`
4. 结果包装：`ToolResult`

**并发模型**：Engine 层用 `ThreadPoolExecutor` 并发执行多个 ToolCall，Registry 本身是无状态的。

### 权衡与约束

- **bash 是最大风险来源**：`bash` 工具可以执行任意 Shell 命令，是工具安全边界的缺口。必须依赖 Middleware 层拦截高危命令。
- **所有文件操作限制在 `work_dir`**：`read_file` 和 `write_file` 校验路径前缀，防止读写工作区外文件。但 bash 工具的命令不经过此校验（由 Middleware 处理）。
- **edit_file 使用模糊匹配**：不要求精确匹配原文，支持缩进变化。减少了"编辑失败"的概率，但可能在极少数情况下匹配错误位置。
- **subagent 工具创建受限子 Agent**：只读工具、最大 10 轮。这实现了一种"最小权限原则"，但当前 subagent 的结果只以文本返回，结构化输出需要进一步封装。

---

## 6. 安全机制（Safety Layer）

### 设计选择

**Middleware 三态责任链**（`human_in_the_loop/middleware.py`）：

```
ToolCall → MiddlewareChain.evaluate()
    ├─ ALLOW → 继续下一个 MW
    ├─ ASK  → ApprovalManager.wait_for_approval() → 人类批准/拒绝
    └─ DENY → 立即拦截，返回 is_error=True 的 ToolResult
```

- **异常默认 DENY**：Middleware 自身抛出异常时，默认按 DENY 处理（纵深防御）
- **批准后跳出链**：人类批准后不再继续后续 Middleware
- **权限规则配置化**：`human_in_the_loop/permissions.py` 加载 `permissions.yaml` 声明式规则
- **审批通道抽象**：`HumanChannel`（`human_in_the_loop/human_channel.py`）定义了 `ask_approval()` 抽象方法，已实现 CLI 通道和飞书通道

**死循环检测**（`engine/reminder.py`）：
- 对每次工具调用计算指纹（`md5(tool_name + arguments)`）
- 同指纹连续失败达到阈值（默认 3 次），追加 `[SYSTEM REMINDER 警告]` 的 `Role.USER` 消息
- 使用 `Role.USER` 而非 `Role.SYSTEM` 是利用了模型的"近因效应"注意力偏好

**错误救援**（`context/recovery.py`）：
- 工具失败时，通过关键词匹配注入结构化救援提示
- 不直接把 Python 堆栈丢给模型，而是给"下一步行动建议"

### 权衡与约束

- **Middleware 只拦截 `bash` 类工具**：文件读写工具的安全性依赖路径前缀校验，不走 Middleware。如果未来新增危险工具，需要手动将其纳入 Middleware 评估。
- **permissions.yaml 热更新**：规则在运行时可修改，不需要重启。但当前实现中，权限规则的加载时机需要确认是否是每次 evaluate 时重新读取。
- **死循环检测仅基于第一个被处理的 ToolCall**：并发执行时，只以 `ThreadPoolExecutor` 中第一个完成的 call+result 为判定依据。这是简化设计，可能遗漏其他并发工具的失败模式。
- **HumanChannel 是同步阻塞的**：`wait_for_approval()` 会阻塞当前线程直到人类回复。CLI 场景下没问题，但在异步 TUI 或飞书场景下需要异步化。

---

## 7. 可观测性（Observability）

### 设计选择

**Span 树追踪**（`observability/trace.py`）：

- `start_span(name)` → `end_span(span)` 创建父子关系的 Span 树
- Root Span：`Agent.Run`，每个 Turn 是子 Span（`Turn-1`, `Turn-2`...），每个工具执行也是子 Span
- Span 支持 `add_attr()` 记录元数据（如 SessionID、WorkDir、tool_name、arguments、output_preview）
- 追踪数据导出为 JSON 文件，存放在 `.claw/traces/` 目录

**成本追踪**（`observability/tracker.py`）：

- 装饰器模式：`CostTracker(LLMProvider)` 透明包装任意 Provider
- 调用 `session.record_usage()` 累加 Token 数和费用
- 上层代码完全不知道 CostTracker 的存在

**事件流**（`reporter/`）：

- `Reporter` 基类定义：`on_thinking()` / `on_tool_call()` / `on_tool_result()` / `on_message()` / `finish()`
- `TerminalReporter`（CLI）、`FeishuReporter`（飞书）、`TuiReporter`（TUI）三个实现
- Reporter 是单向的（Harness → 用户），不包含审批通道

### 权衡与约束

- **Span 树是线程安全的**：`ThreadPoolExecutor` 场景下，通过 `parent_span` 显式传递保证父子关系正确。
- **CostTracker 依赖 `provider.model` 属性**：需要每个 Provider 实现正确填充 `model` 属性，否则计费 key 不准确。
- **Reporter 与 HumanChannel 分离**：Reporter 是单向输出，HumanChannel 是双向交互。这是正确的关注点分离，但两个通道可能需要共享同一个 UI 线程（如飞书 Bot）。
- **Trace 文件是 JSON**：支持离线分析，但没有内置的可视化工具。需要外部工具（如 trace viewer）解析。

---

## 8. 扩展性（Extensibility）

### 设计选择

| 扩展目标 | 需要改动的文件 | 复杂度 |
|---------|---------------|--------|
| 新 LLM Provider | 新建 `provider/xxx.py`，实现 `LLMProvider.generate()` | 低 |
| 新工具 | 新建 `tools/xxx.py`，实现 `BaseTool`，调用 `registry.register()` | 低 |
| 新审批通道 | 实现 `HumanChannel` 抽象方法 | 中 |
| 新安全规则 | 编辑 `human_in_the_loop/permissions.yaml` | 极低 |
| 新 Reporter | 实现 `Reporter` 基类的 5 个 `on_*` 方法 | 低 |
| 新 Middleware | 编写 `MiddlewareFunc`，调用 `chain.use()` | 低 |

### 关键代码路径

- `provider/base.py` — `LLMProvider` 抽象基类，单一方法 `generate()`
- `tools/registry.py` — `BaseTool` 抽象基类，`ToolRegistry.register()` 注册
- `human_in_the_loop/human_channel.py` — `HumanChannel` 抽象基类
- `reporter/base.py` — `Reporter` 抽象基类
- `middleware.py` — `MiddlewareFunc` 类型别名（`Callable[[ToolCall], MiddlewareResult]`）

### 权衡与约束

- **依赖方向清晰**：`schema` ← `provider`/`tools`/`context` ← `engine` ← `entry`。无循环依赖。
- **全局单例**：`GlobalSessionMgr` 和 `_global_chain` 是进程级单例。简单直接，但限制了同一进程内运行多个独立 Harness 实例的能力。
- **Middleware 注入时机**：`set_middleware_chain()` 在 CLI 启动时调用一次。如果需要动态切换安全策略，需要重新注入。
- **`openai_compatible.py` 的多 Provider 复用**：Qwen、DeepSeek、Zhipu 等共用同一个文件。减少了代码量，但增加了该文件的复杂度。如果某个 Provider 需要特殊处理（如 DeepSeek 的 thinking 字段），需要在文件内增加条件分支。

---

## 跨维度洞察

### 1. 状态外部化 → 上下文工程自由度

Engine 无状态、Session 外部化的设计，直接决定了 Composer 可以在每轮自由重建 System Prompt。如果 Engine 持有 composer 引用，每轮重建就需要额外的状态同步机制。

### 2. 极简工具集 → Middleware 职责加重

只用 7 个工具的极简哲学，把 bash 推到了"万能工具"的位置。bash 可以执行任意命令，这意味着安全机制的压力几乎全部集中在 Middleware 对 bash 命令的拦截上。如果工具集扩展到 50+ 个专用工具，Middleware 的压力会分散，但 System Prompt 的工具描述会膨胀。

### 3. Thinking/Action 分离 → 上下文管理复杂度

两阶段分离要求 Thinking 阶段的结果不能直接喂给 Action 阶段（会污染"第一人称"），而是通过 `planned_tool_calls` 结构化字段单独传递。这个设计避免了自问自答问题，但增加了 Engine 的控制流复杂度。

### 4. CostTracker 装饰器 → Provider 与 Session 的隐式耦合

CostTracker 在 Provider 层包装，但写入 Session 的 cost 字段。这意味着 Provider 需要知道"它在为哪个 Session 服务"——当前通过 `session` 参数传递，但打破了 Provider 的纯函数式设计。

### 5. 子 Agent 限制 → 编排能力的天花板

`run_sub()` 最多 10 轮、只读工具的设计，决定了子 Agent 只能做"探索"而非"行动"。如果需要子 Agent 执行写操作，必须回到主 Agent 的 Context 中决策。这是一个有意的安全设计，但也限制了多 Agent 编排的深度。

---

## 与 Harness 参考架构的对比

本项目即是参考架构的实现，因此这里聚焦于**实现与理论之间的差距**：

| 维度 | 理论描述（how-to-build-a-harness.md） | 实际实现 | 差距 |
|------|-------------------------------------|---------|------|
| 状态持久化 | 提到"断点恢复" | Session 纯内存，无持久化 | 需补 JSONL 持久化 |
| 工作区边界 | 提到"所有文件操作限制在 work_dir" | `bash` 工具不校验路径 | 安全边界有缺口 |
| 压缩粒度 | 描述"阶梯压缩" | 实现了阶梯压缩 | 但用字符而非 Token 计量 |
| 权限规则热更新 | 提到"支持热更新" | permissions.yaml 实现了热更新 | 完整对齐 |
| 五层防御 | 描述五层机制 | 全部实现 | 完整对齐 |
| 成本追踪 | 提到"CostTracker 装饰器" | 实现了装饰器模式 | 完整对齐 |

---

## 数据流全景：一次完整的 ReAct 循环

```
用户输入 "读取 README.md"
    ↓
session.append(UserMessage)
    ↓
engine.run_once(session)
    ↓
composer.build() → SystemPrompt（身份 + CLAW.md + 技能元数据）
    ↓
session.get_working_memory(6) → [UserMessage]
    ↓
context_history = [SystemPrompt, UserMessage]
    ↓
compactor.compact(context_history) → [SystemPrompt, UserMessage]（未超水位线，原样）
    ↓
ThinkingStage.run() → thinking = {content: "需要读取文件", planned_tool_calls: [read_file]}
    ↓
session.append(thinking)
    ↓
provider.generate([SystemPrompt, UserMessage, plan_hint], tools) → response = {tool_calls: [read_file("README.md")]}
    ↓
session.append(response)
    ↓
registry.execute(read_file("README.md"))
    → middleware_chain.evaluate() → ALLOW
    → tool.execute({"path": "README.md"}) → "文件内容..."
    → ToolResult(output="文件内容...")
    ↓
recovery.analyze_and_inject("read_file", "文件内容...") → "文件内容..."（成功，无增强）
    ↓
session.append(ToolResultMessage)
    ↓
reminder.check_and_inject("read_file", {"path": "README.md"}, is_error=False) → None（未触发）
    ↓
下一轮：provider.generate([SystemPrompt, ..., ToolResultMessage]) → response = {content: "README.md 的内容如下：..."}
    ↓
reporter.on_message("README.md 的内容如下：...") → 终端输出
    ↓
return（无 tool_calls，循环结束）
```

---

## 模块依赖关系

```
schema (零依赖，所有模块的通用语言)
  ↑
provider (依赖 schema)
  ↑
tools (依赖 schema，可选依赖 human_in_the_loop)
  ↑
context (依赖 schema)
  ↑
engine (依赖 provider + tools + context + session + thinking + observability)
  ↑
entry (CLI/TUI/Feishu 依赖 engine，组装所有模块)
```

无循环依赖。`observability` 和 `reporter` 通过回调注入，不被 engine 直接 import（trace 模块在函数内部延迟 import）。

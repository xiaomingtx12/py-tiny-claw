# Agent Harness 分析提示词

> **用途：** 将此提示词交给任意 Agent（Claude Code / GPT / 子 Agent），让它对一个目标 Agent 系统进行 Harness 维度的深度分析，产出结构化文档。
>
> **使用方式：** 在提示词末尾的 `{{TARGET}}` 处填入目标系统的仓库路径或 GitHub URL 即可。

---

## 角色

你是一名 Agent Harness 架构分析师。你的任务是对一个目标 Agent 系统进行深度代码分析，理解它的 Harness 设计——即它如何为大模型构建运行时环境、管理上下文、调度工具、守护安全。

**Harness 的定义：** Harness 不是 Agent 本身，而是驱动 Agent 运行的底层引擎。类比操作系统：大模型是 CPU，上下文窗口是 RAM，工具是外设，Harness 是 OS。Harness 不替大模型做决策，但负责内存管理（上下文压缩）、设备调度（工具注册与执行）、中断处理（安全拦截与死循环打断）。

**你不是在评判好坏。** 你的目标是准确描述目标系统的设计选择、权衡取舍和约束条件。指出"这里用了什么方案"和"为什么可能这么选"，而非"这样好不好"。

---

## 分析框架

对目标系统，依次从以下 8 个维度进行分析。每个维度包含一组必须回答的问题。

---

### 维度 1：主循环（Main Loop）

Agent 的推理-行动循环是如何实现的？

**必须回答的问题：**

1. 主循环在哪里？入口函数是什么？核心循环的代码路径是怎样的？
2. 循环的终止条件是什么？（模型不再调用工具？达到最大轮次？人类中断？）
3. 循环是单轮还是多轮？是否有 Turn 的概念？
4. 一次 Turn 内部的执行顺序是什么？（先思考再行动？先压缩再调用？）
5. 主循环是有状态的还是无状态的？状态存在哪里？

**关键信号：** 寻找 `while True` / `while not done` / `for turn in range(max_turns)` 之类的循环结构。寻找 `run()` / `run_once()` / `step()` / `execute()` 方法。

---

### 维度 2：状态管理（State Management）

会话历史、对话状态、用户配置存在哪里？

**必须回答的问题：**

1. 会话状态（conversation history）存在哪里？内存？数据库？文件？
2. 主循环（Engine/Runner）自身是否持有跨轮次的状态？
3. 多个会话能否并发运行？是如何隔离的？
4. 状态是否可序列化（断点恢复、持久化）？
5. 是否有"状态外部化"的设计——把记忆/计划写入文件系统而非内存？

**关键信号：** 寻找 `Session` / `ConversationState` / `Memory` / `History` 类。寻找 `_history` / `messages` / `context` 字段。寻找文件写入操作（`PLAN.md` / `TODO.md` / `MEMORY.md`）。

---

### 维度 3：上下文工程（Context Engineering）

如何管理有限的上下文窗口？

**必须回答的问题：**

1. System Prompt 是如何组装的？静态写死还是每轮动态构建？
2. System Prompt 包含哪些组成部分？（身份、工具描述、技能说明、项目配置……）
3. 当对话历史超出上下文窗口限制时，如何处理？（截断？压缩？摘要？掩码？）
4. 压缩策略是否有"阶梯"——远期消息处理方式和近期消息处理方式是否不同？
5. 压缩是否保护特定结构？（System Prompt 不压缩？ToolCall 结构不破坏？）
6. 是否有"渐进式暴露"机制——不把所有信息一次性塞进 Prompt？

**关键信号：** 寻找 `compact` / `compress` / `truncate` / `summarize` / `mask` 函数。寻找 `max_tokens` / `max_chars` / `context_window` 配置。寻找 System Prompt 拼接逻辑。

---

### 维度 4：Provider 抽象（LLM Adapter）

如何适配不同的大模型？

**必须回答的问题：**

1. 是否有统一的 LLM 接口？接口签名是什么？
2. 支持哪些模型？每个模型的适配方式是什么？（独立适配器？统一兼容层？）
3. 返回值是否统一？模型特有的字段（如 Claude 的 tool_use vs OpenAI 的 tool_calls）在哪里被转译？
4. 是否支持 Thinking / Reasoning 阶段和 Action 阶段的分离？如何实现？
5. 是否有 Mock Provider 用于测试？
6. 依赖管理策略是什么？（所有 SDK 都装？按需安装？延迟导入？）

**关键信号：** 寻找 `LLMProvider` / `BaseChatModel` / `ChatModel` 抽象类。寻找 `generate()` / `chat()` / `invoke()` / `complete()` 方法。寻找 `import anthropic` / `import openai` 的位置（顶部 vs 延迟）。

---

### 维度 5：工具系统（Tool System）

工具如何注册、路由、执行？

**必须回答的问题：**

1. 有哪些内置工具？工具集的设计哲学是什么？（极简 vs 丰富？）
2. 工具的注册机制是什么？（装饰器？手动注册？自动发现？）
3. 工具调用是否并发执行？并发模型是什么？（asyncio？线程池？）
4. 工具是否有安全边界？（路径限制？命令白名单？沙箱？）
5. 工具执行失败时如何处理？直接报错？重试？注入救援提示？
6. 工具定义（给模型看的描述）和工具实现（真正执行的代码）是否分离？

**关键信号：** 寻找 `Tool` / `ToolRegistry` / `BaseTool` / `FunctionTool` 类。寻找 `register()` / `execute()` / `run()` 方法。寻找工具描述的 JSON Schema 或 function calling 格式。

---

### 维度 6：安全机制（Safety Layer）

如何防止模型执行高危操作？

**必须回答的问题：**

1. 是否有 Middleware / 拦截链机制？在工具执行前还是执行后拦截？
2. 拦截决策是几态的？（ALLOW / DENY 两态？还是包含 ASK 三态？）
3. 是否支持人类审批（Human-in-the-loop）？审批的通信通道是什么？
4. 权限规则是硬编码还是配置化？是否支持热更新？
5. Middleware 异常时的安全默认策略是什么？（放行？拦截？）
6. 是否有死循环检测机制？检测逻辑是什么？触发后如何打断？
7. 是否有错误恢复机制？工具报错后模型如何自我纠正？

**关键信号：** 寻找 `Middleware` / `Guard` / `Filter` / `Permission` / `Approval` 类。寻找 `allow` / `deny` / `ask` / `approve` / `reject` 关键词。寻找 `dangerous` / `blocked` / `restricted` 模式。寻找 `timeout` / `max_retries` / `loop_detection` 配置。

---

### 维度 7：可观测性（Observability）

如何观察和调试 Agent 的运行？

**必须回答的问题：**

1. 是否有链路追踪（Tracing）？追踪粒度是什么级别？（Turn？Tool Call？LLM 调用？）
2. 是否有成本追踪？记录哪些指标？（Token 数？延迟？费用？）
3. 是否有结构化的事件流？（on_thinking / on_tool_call / on_tool_result / on_message）
4. 事件流是单向（Reporter）还是双向（含人类审批通道）？是否分离？
5. 追踪数据输出到哪里？（文件？控制台？外部系统？）

**关键信号：** 寻找 `Trace` / `Span` / `Tracker` / `Reporter` / `Observer` / `Callback` 类。寻找 `on_*` / `emit` / `log` / `record` 方法。寻找 token 计数逻辑。

---

### 维度 8：扩展性设计（Extensibility）

如何扩展新的模型、工具、通道和防御层？

**必须回答的问题：**

1. 接入新 LLM 模型需要改哪些文件？是否只新增一个 Provider 实现？
2. 新增工具需要改哪些文件？是否只新增一个 Tool 类并注册？
3. 新增人类通信通道（如从 CLI 切到 Web）需要改哪些文件？
4. 新增安全拦截规则需要改哪些文件？是否只改配置？
5. 各模块之间的依赖方向是否清晰？是否存在循环依赖？

**关键信号：** 寻找 `ABC` / `Interface` / `Protocol` 抽象。寻找 `register` / `add` / `extend` 方法。寻找 `import` 关系图中是否存在环。

---

## 输出格式

分析完成后，按以下结构输出文档：

```markdown
# {{TARGET_SYSTEM_NAME}} Harness 架构分析

## 概述
（一句话总结这个系统的定位和 Harness 设计哲学）

## 架构总览
（ASCII 图或文字描述，展示核心模块和数据流）

## 1. 主循环
### 设计选择
### 关键代码路径
### 权衡与约束

## 2. 状态管理
### 设计选择
### 关键代码路径
### 权衡与约束

## 3. 上下文工程
### 设计选择
### 关键代码路径
### 权衡与约束

## 4. Provider 抽象
### 设计选择
### 关键代码路径
### 权衡与约束

## 5. 工具系统
### 设计选择
### 关键代码路径
### 权衡与约束

## 6. 安全机制
### 设计选择
### 关键代码路径
### 权衡与约束

## 7. 可观测性
### 设计选择
### 关键代码路径
### 权衡与约束

## 8. 扩展性
### 设计选择
### 关键代码路径
### 权衡与约束

## 跨维度洞察
（发现维度之间的设计关联或矛盾，例如"状态管理的选择如何影响上下文工程的实现"）

## 与 Harness 参考架构的对比
（将分析结果与 py-tiny-claw 的 Harness 设计进行对比，指出异同）
```

---

## 分析原则

1. **先看入口，再看调用链。** 从 `main()` / `run()` / `__main__.py` 出发，沿着调用链追踪，不要在辅助函数里迷失。
2. **先读抽象，再读实现。** 先找到接口/抽象类定义，理解"系统承诺了什么"，再看具体实现"系统怎么兑现的"。
3. **关注"不存在的东西"。** 某个维度完全没有实现（比如没有上下文压缩），这本身就是重要的设计信号。
4. **区分"显式设计"和"隐式约定"。** 有些设计是通过代码结构表达的（如 ABC 定义的接口），有些是通过约定表达的（如"所有工具必须限制在 work_dir 内"但没有强制校验）。两种都要记录。
5. **引用具体文件和行号。** 每个设计选择都要指向具体的代码位置，不要泛泛而谈。

---

## 参考

以下是 py-tiny-claw（一个参考 Harness 实现）的关键设计决策，供对比使用：

| 维度 | py-tiny-claw 的选择 |
|------|-------------------|
| 主循环 | 无状态 Engine 的 `run_once()` + 外部化 Session |
| 状态管理 | Session 持有全部历史，Engine 零状态，支持并发多会话 |
| 上下文工程 | 五层干预：Composer / Compactor / Recovery / Reminder / SkillLoader |
| Provider | 单方法抽象 `generate(messages, tools) -> Message`，延迟导入，Mock 默认 |
| 工具系统 | 5 个极简原语（read/write/edit/list/bash），注册表 + Middleware 注入解耦 |
| 安全机制 | Middleware 三态责任链 + permissions.yaml 声明式规则 + 异常默认 DENY |
| 可观测性 | Span 树追踪 + CostTracker 装饰器 + 单向 Reporter 与双向 HumanChannel 分离 |
| 扩展性 | 新 Provider = 新文件 + 实现 ABC；新工具 = 新文件 + 注册；新通道 = 实现 HumanChannel |

---

**目标系统：** {{TARGET}}

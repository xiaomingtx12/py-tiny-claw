# 怎么做一个 Harness 系统

## 问题

当开发者试图构建一个能自主使用工具、完成复杂任务的 AI Agent 时，最先想到的通常是引入一个 Agent 框架（LangChain、AutoGen 等）。这些框架提供了现成的链（Chain）、图（Graph）和状态机，看起来开箱即用。

但在真实生产环境中，框架模式会暴露出三个根本性矛盾：

1. **上下文失控**：框架把几十个工具描述一股脑塞进 System Prompt，大模型的注意力被严重稀释，导致"降智"和幻觉。
2. **状态失控**：框架在内存中维护复杂的隐式状态机。对话轮数一多，模型得"健忘症"；遇到顽固报错，模型陷入死循环。由于状态被封装在黑盒里，人类无法中途干预。
3. **边界失控**：Agent 拥有执行代码、修改文件的能力，但缺乏底层的物理拦截机制。模型一旦幻觉触发高危操作，后果无法挽回。

这三个矛盾的根源在于：**框架试图替大模型做决策（路由、编排、意图识别），而现代大模型本身已经具备顶级的规划和工具调用能力。框架不再是"加速器"，反而成了"绊脚石"。**

## 解决方案：Harness

Harness（驾驭工程）的核心思想可以用一句话概括：

> **不替大模型思考，但为它构建一套严格的物理运行环境。**

用计算机体系结构做类比：

| OS 概念 | Harness 对应物 | 职责 |
|---------|--------------|------|
| CPU | 大模型 | 负责推理和规划，Harness 不干涉 |
| RAM（内存）| 上下文窗口 | 极其珍贵，必须严格管理回收 |
| 外设（硬件）| 工具集 | 通过统一接口调度，限制在安全边界内 |
| 系统中断 | Middleware 拦截 | 在高危操作发生前物理阻断 |
| GC（垃圾回收）| 上下文压缩 | 阶梯降级，榨干最后一点 Token 空间 |
| 内核态/用户态 | 权限控制 | 区分"只读"和"写入"操作的审批策略 |

Harness 不是一个框架。它不定义业务流程图，不替模型决定下一步该做什么。它只做三件事：

1. **管理上下文**（压缩、组装、救援）
2. **调度工具**（注册、路由、并发执行）
3. **守护安全**（拦截、审批、打断死循环）

## 从零构建 Harness 的步骤

下面以 py-tiny-claw 的实现为例，说明构建一个完整 Harness 系统需要经历的六个阶段。

### 第一阶段：核心引擎（The Main Loop）

目标：实现一个能让大模型"思考 → 行动 → 观察"的最小循环。

**需要的模块：**

```
schema/      → 定义协议：Message、ToolCall、ToolResult、ToolDefinition
provider/    → LLM 统一接口：generate(messages, tools, tool_choice) -> Message
tools/       → 工具注册表：register(name, tool) + execute(tool_call) -> ToolResult
engine/      → ReAct 主循环：while True → 调 Provider → 有 ToolCall 则执行 → 没有则退出
```

**关键设计决策：**

- `schema` 是所有模块的"通用语言"。Provider 返回 `Message`，工具返回 `ToolResult`，Engine 把它们串起来。跨模块通信只用这一套结构，不允许各模块自己发明消息格式。
- Provider 抽象为单一方法 `generate()`。无论是 Claude、GPT 还是本地模型，只要实现这一个方法就能接入。
- 工具集采用**注册表模式**：每个工具是独立的类，实现 `execute(arguments) -> ToolResult`，通过 `ToolRegistry` 统一注册和路由。

**最小可用版本的 Main Loop 伪代码：**

```python
def run_once(session, provider, registry):
    while True:
        messages = session.get_working_memory()
        response = provider.generate(messages, registry.definitions())

        if not response.tool_calls:
            break  # 任务完成

        for call in response.tool_calls:
            result = registry.execute(call)
            session.append(Message(role=TOOL, content=result.content))
```

**验证标准：** 用 MockProvider（不依赖 API Key）跑通"用户提问 → 模型请求工具 → 工具返回结果 → 模型输出最终回答"的完整链路。

### 第二阶段：上下文工程（Context Engineering）

目标：解决"上下文窗口不够用"和"System Prompt 怎么写"两个核心问题。

**需要的模块：**

```
context/composer.py   → 每轮重建 System Prompt（不缓存，因为工作区文件可能随时变）
context/compactor.py  → 阶梯压缩：远期历史全掩码 + 短期历史头尾截断
context/skill.py      → 渐进式技能暴露：只注入元数据，按需加载完整内容
```

**阶梯压缩策略（Compactor）：**

上下文窗口是稀缺资源。Compactor 的核心思想是"远粗近细"：

| 历史距离 | 策略 | 原因 |
|---------|------|------|
| 远期（>2 轮前）| 全掩码：大的 ToolResult 替换为 `[已省略 N 字]` | 远期细节对当前推理价值低 |
| 近期（最近 2 轮）| 头尾截断：保留开头和结尾，中间截断 | 近期上下文需要保留关键信息 |
| System Prompt | 不压缩 | 核心指令不能丢失 |
| ToolCall 结构 | 不压缩 | 保持调用链完整性，模型需要知道"我之前调了什么" |

**System Prompt 组装（Composer）：**

每轮重新组装，按优先级拼接：

1. 核心身份（固定的 agent 身份描述）
2. Plan Mode 规则（如果开启）
3. 项目专属配置（`CLAW.md` 等工作区文件）
4. 技能元数据（名称 + 描述，不含完整内容）

**验证标准：** 给一个 3000 行的大文件读取任务，观察 Compactor 是否正确压缩而不丢失模型的推理意图。

### 第三阶段：极简工具集（Minimal Toolset）

目标：贯彻"工具越少，上下文越干净，模型越聪明"的哲学。

**推荐的最小工具集：**

| 工具 | 能力类型 | 说明 |
|------|---------|------|
| `read_file` | 感知（只读）| 读取工作区内文件 |
| `list_dir` | 感知（只读）| 列出目录内容 |
| `write_file` | 行动（写入）| 写入/覆盖文件 |
| `edit_file` | 行动（写入）| 精准编辑（模糊匹配 + 替换） |
| `bash` | 行动（万能）| 执行任意 Shell 命令 |

为什么只用 5 个工具就够了？因为有了 `bash`，大模型可以自己运行 `git`、`grep`、`curl`、`python`……它不需要你预装 50 个专用工具。工具越多，System Prompt 中的工具描述就越长，模型的有效注意力就越少。

**工具的安全边界：**

所有文件操作必须限制在 `work_dir`（工作区）内。`bash` 工具是最大的风险来源，必须配合第四阶段的 Middleware 使用。

**验证标准：** 模型能通过 `read_file` + `bash` 完成"读取代码 → 运行测试 → 修复报错"的完整链路。

### 第四阶段：安全防线（Safety Layer）

目标：在工具执行前建立物理拦截机制，防止高危操作。

**需要的模块：**

```
human_in_the_loop/middleware.py   → 责任链模式：ALLOW / ASK / DENY 三态决策
human_in_the_loop/approval.py    → 异步审批：阻塞等待人类放行
human_in_the_loop/permissions.yaml → 声明式规则：哪些命令需要拦截
```

**Middleware 责任链的工作方式：**

```
ToolCall 进入
    ↓
Middleware 1: is_dangerous_command?
    ├─ ALLOW → 继续下一个 Middleware
    ├─ DENY  → 直接拦截，返回错误给模型
    └─ ASK   → 阻塞，发审批请求给人类，等待放行/拒绝
    ↓
所有 Middleware 通过 → 执行工具
```

**异常默认 DENY（纵深防御）：** 如果 Middleware 自身抛出异常，安全侧决策是拦截而非放行。

**权限规则配置化（permissions.yaml）：**

```yaml
rules:
  - pattern: "rm\\s+-rf"
    action: deny
    reason: "禁止递归删除"
  - pattern: "git\\s+push.*--force"
    action: ask
    reason: "强制推送需要审批"
```

规则通过正则匹配工具的 `name + arguments`，支持热更新（不需要重启）。

**验证标准：** 模型试图执行 `rm -rf /` 时被物理拦截，返回 `is_error=True` 的 ToolResult 给模型，模型收到错误后调整策略。

### 第五阶段：稳定性控制（Stability Control）

目标：解决"模型陷入死循环"和"工具报错后模型无法自恢复"两个顽疾。

**需要的模块：**

```
engine/reminder.py       → 死循环检测：同指纹连续失败 N 次 → 注入系统提醒
context/recovery.py      → 错误救援：工具失败后追加"救援指南"提示
```

**死循环检测（ReminderInjector）：**

对每次工具调用计算指纹（md5(tool_name + arguments)）。当同指纹连续失败达到阈值（默认 3 次），往 Session 追加一条 `Role.USER` 的系统提醒：

```
[SYSTEM REMINDER 警告]：你已经连续 3 次执行完全相同的工具调用并失败。
请停下来重新思考策略，而不是机械重试。
```

为什么用 `Role.USER` 而不是 `Role.SYSTEM`？因为大模型对最近的 User 消息有更强的"近因效应"注意力。

**错误救援（RecoveryManager）：**

当工具执行失败时，不是把原始 Python 堆栈直接丢给模型（模型经常"看不懂"），而是通过关键词匹配注入结构化的救援提示：

```
[系统救援指南]：bash 命令执行失败。
建议：1) 检查命令语法 2) 确认工作目录 3) 尝试分步执行
```

**验证标准：** 模型连续 3 次用相同参数调用 `bash` 失败后，收到系统提醒并改变策略；工具报错后模型能根据救援提示自我纠正。

### 第六阶段：可观测性（Observability）

目标：让 Harness 的内部运行变得"可见"，支持调试、审计和成本控制。

**需要的模块：**

```
observability/trace.py    → 链路追踪：Span 树，记录每个操作的耗时和关系
observability/tracker.py  → 成本追踪：透明包装 Provider，记录 token 用量和费用
reporter/                 → 事件流：on_thinking / on_tool_call / on_tool_result / finish
```

**Span 追踪的工作方式：**

每次 ReAct 循环产生一棵 Span 树：

```
run_once (3.2s)
├── prompt_composer.build (0.01s)
├── compactor.compact (0.02s)
├── thinking_stage.run (1.1s) {tokens: 500}
├── provider.generate (1.5s) {tokens: 1200}
├── tool_execution (0.5s)
│   ├── bash.execute (0.3s) {command: "ls -la"}
│   └── read_file.execute (0.2s) {path: "main.py"}
└── reminder.check (0.01s)
```

Span 树导出为 JSON 文件，存放在 `.claw/traces/` 目录，支持离线分析。

**成本追踪（CostTracker）：**

用装饰器模式透明包装任何 `LLMProvider`：

```python
class CostTracker(LLMProvider):
    def __init__(self, inner: LLMProvider):
        self._inner = inner

    def generate(self, messages, tools, tool_choice):
        response = self._inner.generate(messages, tools, tool_choice)
        self._record_usage(response.usage)  # 记录 token 数和费用
        return response  # 返回值不变
```

上层代码完全不知道 CostTracker 的存在——这是装饰器模式的典型应用。

**验证标准：** 跑完一次任务后，能在 `.claw/traces/` 中找到完整的 Span 树 JSON，并在 Session 中看到累计的 token 用量和费用。

## 架构总览

六个阶段完成后，Harness 的完整架构如下：

```
┌─────────────────────────────────────────────────────────┐
│                    Entry Layer                           │
│  CLI / TUI / Feishu Bot                                  │
└────────────────────────┬────────────────────────────────┘
                         │ 组装 + 启动
┌────────────────────────▼────────────────────────────────┐
│                 Engine Layer (无状态)                     │
│                                                          │
│  ┌──────────┐  ┌──────────┐  ┌───────────────────────┐ │
│  │ AgentEngine│  │ Reminder │  │ ThinkingStage         │ │
│  │ (Main Loop)│  │ Injector │  │ (Phase 1: 规划)       │ │
│  └─────┬─────┘  └──────────┘  └───────────────────────┘ │
│        │                                                  │
│  ┌─────▼─────────────────────────────────────────────┐  │
│  │ Context Engineering Layer                           │  │
│  │  Composer → Compactor → Recovery → SkillLoader     │  │
│  └───────────────────────────────────────────────────┘  │
└────────────────────────┬────────────────────────────────┘
                         │
┌────────────────────────▼────────────────────────────────┐
│                 Action Layer                             │
│                                                          │
│  ┌──────────────┐  ┌──────────────┐  ┌──────────────┐  │
│  │ ToolRegistry  │  │ MiddlewareChain│  │ ApprovalMgr  │  │
│  │ (路由 + 执行) │  │ (ALLOW/ASK/DENY)│  │ (异步审批)   │  │
│  └──────┬───────┘  └──────────────┘  └──────────────┘  │
│         │                                                │
│  ┌──────▼───────────────────────────────────────────┐   │
│  │ Tools: read_file | write_file | edit_file | bash │   │
│  └──────────────────────────────────────────────────┘   │
└────────────────────────┬────────────────────────────────┘
                         │
┌────────────────────────▼────────────────────────────────┐
│                 Protocol Layer                           │
│  schema/Message  schema/ToolCall  schema/ToolResult      │
│  schema/ToolDefinition  schema/Usage  schema/Permission  │
└────────────────────────┬────────────────────────────────┘
                         │
┌────────────────────────▼────────────────────────────────┐
│                 Provider Layer (可替换)                   │
│  LLMProvider.generate() → Message                        │
│  Anthropic | OpenAI Compatible | Qwen | DeepSeek | Mock  │
└─────────────────────────────────────────────────────────┘
```

## 关键设计原则

### 1. Engine 无状态，Session 外部化

Engine 不持有任何跨轮次的状态。所有会话历史、成本累计、工作目录都存在 Session 中。这意味着同一个 Engine 实例可以并发处理多个 Session，天然支持多会话场景。

### 2. 单一协议，模块解耦

所有模块通过 `schema/` 中定义的数据结构通信。Provider 返回 `Message`，工具返回 `ToolResult`，Engine 把它们串联。任何模块不需要知道其他模块的内部实现。

### 3. 五层防御，层层递进

没有任何单一机制能解决所有安全问题。Harness 通过五层防线组合应对：

| 层 | 机制 | 防什么 | 为什么不够 |
|---|------|-------|-----------|
| 1 | System Prompt | 引导模型行为 | 容易被近因偏差淹没 |
| 2 | Context Compaction | 上下文超限 | 压缩可能丢失信息 |
| 3 | Error Recovery | 工具报错 | 只能处理已知错误模式 |
| 4 | System Reminder | 死循环 | 只在连续失败后触发 |
| 5 | Middleware + Human | 高危操作 | 需要人类在线 |

### 4. 极简工具，信任模型

不要给模型 50 个工具。给它 5 个完备的基础原语，让它自己用 `bash` 去组合。工具越少，上下文越干净，模型越聪明。

### 5. 可观测性不是可选项

没有 Tracing 和成本追踪的 Harness 是盲飞。每次推理循环的 Span 树和 Token 用量必须可查，这是调试和优化的唯一依据。

## 常见陷阱

| 陷阱 | 后果 | 解法 |
|------|------|------|
| 在 Engine 内部维护会话状态 | 无法并发，断点恢复困难 | Engine 无状态，Session 外部化 |
| 把所有上下文干预逻辑塞进一个函数 | 500 行 god function，无法独立测试 | 5 个独立干预模块，各管各的 |
| 用框架的 DAG 编排替模型做决策 | 模型能力被框架上限锁死 | 只提供运行时环境，让模型自主规划 |
| System Prompt 缓存 | 工作区文件改了但 Prompt 没更新 | 每轮重建，不缓存 |
| Middleware 异常时默认放行 | 安全漏洞 | 异常默认 DENY |
| 工具不做工作区边界检查 | 模型可能读写工作区外的文件 | 所有文件操作校验路径前缀 |
| 只有 ALLOW/DENY 两态 | 无法支持"需要人类审批"的场景 | 引入 ASK 三态决策 |

## 相关文档

- [README-flow.md](README-flow.md) — 完整执行流程图与模块介入点对照
- [01-02-agent-loop.md](01-02-agent-loop.md) — 核心引擎初始化
- [design/01-engine-stateless-session-externalization.md](design/01-engine-stateless-session-externalization.md) — Engine 无状态设计决策
- [design/07-context-intervention-layers.md](design/07-context-intervention-layers.md) — 五层上下文干预职责划分

# Harness 设计模式手册

> 从 py-tiny-claw 的实现中提炼出的可复用 Harness 设计模式。每个模式包含：问题、方案、py-tiny-claw 的具体实现位置、适用场景。

---

## 模式 1：Engine 无状态 + Session 外部化

**问题**：Agent 引擎如何同时支持多会话、断点恢复、并发执行？

**方案**：Engine 不持有任何跨轮次状态。所有会话历史、成本累计、工作目录都存在 Session 中。Engine 是纯执行器，调用时传入 Session，执行完毕后 Session 自包含完整结果。

```
Engine(session) → 读 session.get_working_memory()
               → 写 session.append(response)
               → 读 session.work_dir
```

**py-tiny-claw 实现**：
- `engine/loop.py` → `AgentEngine` 构造时不传 Session，`run_once(session)` 时传入
- `session/session.py` → `Session` 持有 `_history`、`work_dir`、cost 字段
- `Session` 用 `RLock` 保护，天然支持多线程并发

**适用场景**：任何需要并发处理多个独立会话的 Agent 系统。

**对比**：如果 Engine 持有 `_history`，则每个 Engine 实例只能服务一个会话，且"换一个 Session"需要重建 Engine。

---

## 模式 2：单一协议层（Schema as Protocol）

**问题**：多个模块（Provider、Tools、Engine、Context）需要交换数据，如何避免格式不一致？

**方案**：定义一套跨模块通用的数据结构，所有模块只用这套结构通信。

```
schema/
  Message        ← Provider 返回，Engine 传递，Session 存储
  ToolCall       ← Message.tool_calls 的元素
  ToolResult     ← 工具执行结果
  ToolDefinition ← 工具描述（给模型看的 JSON Schema）
  Permission     ← ALLOW/ASK/DENY 三态枚举
```

**py-tiny-claw 实现**：`schema/message.py` 定义 `Message`、`Role`、`ToolCall`、`ToolDefinition`、`ToolResult`。所有模块 import 这些类型，不允许各模块自己发明消息格式。

**适用场景**：任何多模块协作系统，尤其是当模块可以独立替换（如换 Provider）时。

---

## 模式 3：Provider 单方法抽象 + 延迟导入

**问题**：如何让一个 Agent 支持多个 LLM，且不因某个 SDK 未安装而整体崩溃？

**方案**：Provider 抽象为单一方法 `generate(messages, tools, tool_choice) -> Message`。每个 Provider 实现放在独立文件中，用延迟导入（函数内 `import`）避免顶层依赖。

```python
class LLMProvider(ABC):
    @abstractmethod
    def generate(self, messages, available_tools, tool_choice="auto") -> Message: ...
```

**py-tiny-claw 实现**：
- `provider/base.py` — 抽象基类，零依赖
- `provider/anthropic_provider.py` — `import anthropic` 在文件顶部，依赖通过 `pip install -e ".[anthropic]"` 安装
- `provider/mock.py` — 测试默认，无外部依赖
- `provider/openai_compatible.py` — Qwen/DeepSeek/Zhipu 共用，通过配置切换

**适用场景**：任何需要支持多个 LLM 的系统，尤其是开源项目需要避免"装了 5 个 SDK 才能跑"的情况。

---

## 模式 4：注册表模式（Tool Registry）

**问题**：工具如何统一注册、路由、执行，且不与审批逻辑耦合？

**方案**：`ToolRegistry` 只负责"注册 + 路由 + 执行"，审批逻辑通过 `set_middleware_chain()` 注入。

```python
registry.register(read_file_tool)
registry.register(bash_tool)
registry.set_middleware_chain(chain)  # 审审批逻辑注入，Registry 不知道审批细节
```

**py-tiny-claw 实现**：`tools/registry.py`
- `register(tool: BaseTool)` — 注册工具
- `execute(call: ToolCall)` — 路由查找 → Middleware 判定 → 执行 → 包装结果
- `set_middleware_chain(chain)` — 注入审批链

**适用场景**：任何需要动态扩展工具集的系统，尤其是需要在工具执行前插入拦截逻辑的场景。

---

## 模式 5：阶梯压缩（Tiered Compaction）

**问题**：对话历史超出上下文窗口时，如何压缩而不丢失推理能力？

**方案**：按历史距离分层处理，远期粗压缩、近期精保护。

| 层 | 目标 | 策略 |
|---|------|------|
| System Prompt | 不压缩 | 神圣不可侵犯 |
| ToolCall 结构 | 不压缩 | 维系调用链完整性 |
| 远期 ToolResult | 全量掩码 | `[已省略 N 字]` |
| 近期 ToolResult | 掐头去尾 | 保留首尾各 N 字符 |
| 远期 Assistant 长文 | 折叠 | `[早期推理已折叠]` |

**py-tiny-claw 实现**：`context/compactor.py`
- `compact(msgs)` → 判断是否超水位线 → 按 `retain_last_msgs` 划分远期/近期 → 分层处理
- `estimate_length()` → 字符级估算（教学用途足够，生产环境需换 tokenizer）

**适用场景**：任何上下文窗口受限的 LLM 应用。关键洞察是"远期细节对当前推理价值低，但调用链结构必须保留"。

---

## 模式 6：渐进式技能暴露（Progressive Skill Exposure）

**问题**：如果有 20 个可用技能，全注入 System Prompt 会撑爆上下文怎么办？

**方案**：System Prompt 只注入技能的元数据（name + description），完整内容在模型通过 `read_skill` 工具请求时才加载。

```
System Prompt 中：[可用技能] read_git_log: 读取 Git 提交历史 ...

模型决定需要时：read_skill("read_git_log") → 返回完整使用说明
```

**py-tiny-claw 实现**：`context/skill.py` → `SkillLoader`
- `load_metadata()` — 返回所有技能的 name + description，注入 System Prompt
- `load_skill(name)` — 返回完整技能内容，由 `read_skill` 工具调用

**适用场景**：任何技能/工具数量较多的系统。核心是"不要把 50 个工具描述一次性塞给模型"。

---

## 模式 7：Middleware 三态责任链

**问题**：工具执行前需要拦截高危操作，且拦截策略需要可配置、可扩展。

**方案**：Middleware 链，每个 Middleware 返回 ALLOW/ASK/DENY 三态。DENY 立即拦截，ASK 走人工审批，ALLOW 继续下一个。

```
ToolCall → MW1(allow) → MW2(ask) → ApprovalManager → 人类批准 → MW3(allow) → 执行
ToolCall → MW1(allow) → MW2(deny) → 拦截，返回 is_error=True
```

**关键防御纵深**：Middleware 自身抛出异常时，默认按 DENY 处理。

**py-tiny-claw 实现**：`human_in_the_loop/middleware.py`
- `MiddlewareChain.use(mw)` — 挂载 Middleware
- `MiddlewareChain.evaluate(call, approval_manager)` — 遍历链，遇 deny/ask 立即终止
- `permissions.yaml` — 声明式规则，正则匹配 `tool_name + arguments`

**适用场景**：任何需要对 LLM 工具调用做安全拦截的系统。三态比二态（ALLOW/DENY）多了一个"需要人类确认"的中间态，覆盖了大部分真实场景。

---

## 模式 8：CostTracker 装饰器

**问题**：如何透明地记录每次 LLM 调用的 Token 用量和费用，而不侵入 Provider 代码？

**方案**：装饰器模式，包装任意 `LLMProvider`，在 `generate()` 前后记录 usage。

```python
class CostTracker(LLMProvider):
    def __init__(self, inner: LLMProvider, session: Session):
        self._inner = inner
        self._session = session

    def generate(self, messages, tools, tool_choice="auto"):
        response = self._inner.generate(messages, tools, tool_choice)
        self._session.record_usage(response.usage.prompt_tokens, ...)
        return response
```

**py-tiny-claw 实现**：`observability/tracker.py`
- `CostTracker(LLMProvider)` — 包装任意 Provider
- 上层代码用 `provider = CostTracker(real_provider, session)` 即可，后续调用透明

**适用场景**：任何需要成本控制的 LLM 应用。装饰器模式的优势是零侵入——Provider 不知道自己被监控了。

---

## 模式 9：Span 树链路追踪

**问题**：Agent 的一次推理循环涉及多个子操作（Thinking、LLM 调用、工具执行），如何追踪它们的耗时和关系？

**方案**：Span 树，每个操作是一个 Span，有 parent-child 关系。

```
Agent.Run (root)
├── Turn-1
│   ├── LLM.Thinking
│   ├── LLM.Action
│   ├── Tool.Execute (bash)
│   └── Tool.Execute (read_file)
└── Turn-2
    ├── LLM.Action
    └── Tool.Execute (write_file)
```

**py-tiny-claw 实现**：`observability/trace.py`
- `start_span(name)` → `end_span(span)` — 创建/结束 Span
- `span.add_attr(key, value)` — 记录元数据
- `export_trace_to_file(span, work_dir, session_id)` — 导出 JSON
- ThreadPoolExecutor 场景：通过 `parent_span` 参数显式传递父子关系

**适用场景**：任何需要性能分析和调试的 Agent 系统。Span 树比 flat log 更能反映操作的因果关系。

---

## 模式 10：死循环打断（Loop Detection + Reminder Injection）

**问题**：模型陷入死循环时（同参数反复调用同一工具），如何打断而不崩溃？

**方案**：对每次工具调用计算指纹，同指纹连续失败 N 次后，注入一条 `Role.USER` 的系统提醒。用 `Role.USER` 而非 `Role.SYSTEM` 是利用模型的"近因效应"。

**py-tiny-claw 实现**：`engine/reminder.py` → `ReminderInjector`
- `check_and_inject(tool_name, arguments, is_error)` → 返回 `Message | None`
- 指纹算法：`md5(tool_name + str(arguments))`
- 阈值：默认 3 次

**适用场景**：任何长时间运行的 Agent 循环。关键洞察是"机械重试不会自愈，必须有人（或系统提醒）打断模型的惯性"。

---

## 模式 11：错误救援（Error Recovery Injection）

**问题**：工具执行失败后，直接把 Python 堆栈丢给模型，模型经常"看不懂"，继续犯同样的错。

**方案**：不直接报错，而是通过关键词匹配注入结构化的"救援指南"。

```
原始错误：FileNotFoundError: [Errno 2] No such file or directory: 'xxx'

增强后：
[系统救援指南] bash 命令执行失败。
建议：1) 检查命令语法 2) 确认工作目录 3) 尝试分步执行
原始错误：FileNotFoundError: ...
```

**py-tiny-claw 实现**：`context/recovery.py` → `RecoveryManager`
- `analyze_and_inject(tool_name, error_output)` → 返回增强后的错误消息
- 关键词匹配：`"bash"` → bash 救援模板，`"FileNotFoundError"` → 文件操作救援模板

**适用场景**：任何 LLM 工具调用可能失败的系统。核心是"把技术错误翻译成模型能理解的行动建议"。

---

## 模式组合速查

构建一个最小 Harness 需要哪些模式？

| 最小可用 | 推荐扩展 | 生产级 |
|---------|---------|--------|
| 1. Engine + Session | + 5. 阶梯压缩 | + 7. Middleware 三态链 |
| 2. Schema 协议层 | + 6. 渐进式技能暴露 | + 8. CostTracker |
| 3. Provider 抽象 | + 10. 死循环打断 | + 9. Span 树追踪 |
| 4. Tool Registry | + 11. 错误救援 | + 人工审批通道 |

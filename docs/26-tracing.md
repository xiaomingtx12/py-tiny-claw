# 26｜Tracing：Span Tree 链路追踪复盘决策路径

## 问题

CostTracker 解决了"花了多少钱"的问题，但无法回答"为什么花了这么多"。

设想一个真实的生产事故：Agent 在排查线上问题时跑了 5 分钟，经历了 15 轮 ReAct 循环，最终宣告"对不起，我无法修复这个问题"。面对满屏滚动的终端日志，你完全是一头雾水：

- 它在哪一步开始跑偏的？
- 在第 8 个 Turn 时，它发给大模型的上下文到底长什么样？
- 它并发调用的 3 个工具，究竟是哪一个导致了耗时飙升？

大模型本身是一个不可控的"黑盒"。如果不能提供透视这个黑盒的"X 光机"，一旦 Agent 发生异常行为，将陷入无法调试的境地。

## 解决方案

实现轻量级链路追踪系统：用 **Span Tree** 记录 Agent 的完整执行决策树，任务结束后自动导出为 JSON 文件。

### 追踪树结构

一个完整的 Agent 运行周期，天然具备树状结构：

```
Agent.Run (Root Span)                          ← 整个任务的生命周期
├── Turn-1 (Child Span)                        ← 第 1 轮 ReAct 循环
│   ├── LLM.Thinking (Leaf Span)               ← 慢思考阶段
│   ├── LLM.Action (Leaf Span)                 ← 模型推理调用
│   ├── Tool.Execute: read_file (Leaf Span)    ← 工具执行（可并行）
│   └── Tool.Execute: bash (Leaf Span)         ← 工具执行（与上者时间重叠）
├── Turn-2 (Child Span)                        ← 第 2 轮
│   ├── LLM.Action
│   └── Tool.Execute: edit_file
└── Turn-3 (Child Span)                        ← 第 3 轮（无工具调用，任务结束）
    └── LLM.Action
```

每层 Span 记录：名称、开始时间、结束时间、耗时（ms）、元数据（Attributes）、子节点列表。

### ContextVar 实现跨调用栈级联

Python 没有 Go 的 `context.Context`，但有 `contextvars.ContextVar`——它可以实现相同的效果：每次进入新函数时调用 `start_span("Name")`，自动挂载为当前活跃 Span 的子节点。

```
start_span("Agent.Run")
  → ContextVar = root
  start_span("Turn-1")
    → ContextVar = turn1（parent = root）
    start_span("LLM.Action")
      → ContextVar = action（parent = turn1）
      end_span(action)
      → ContextVar = turn1（恢复到父节点）
    end_span(turn1)
    → ContextVar = root（恢复到父节点）
  end_span(root)
  → ContextVar = None（清空）
```

### ThreadPoolExecutor 的跨线程问题

`ContextVar` 在 `ThreadPoolExecutor` 子线程中**不会**自动传播（Python < 3.12）。这意味着工具执行的 Span 会丢失父节点。

解决方案：`start_span()` 提供可选的 `parent_span` 参数，允许调用方显式传递父节点。Engine 在并发执行工具时通过此参数传入当前 Turn Span：

```python
# engine/loop.py 中的并发工具执行
with ThreadPoolExecutor() as executor:
    executor.submit(registry.execute, call, turn_span)  # 显式传入 turn_span
```

```python
# registry.py 中接收 parent_span
def execute(self, call, parent_span=None):
    tool_span = start_span("Tool.Execute", parent_span=parent_span)
    # tool_span 自动挂载为 turn_span 的子节点
```

## Python 模块映射

```
src/tiny_claw/
├── observability/
│   ├── __init__.py   # CostTracker（不受影响）
│   └── trace.py      # Span + start_span + end_span + export_trace_to_file
├── engine/
│   └── loop.py       # run_once 中的 4 层埋点：Root → Turn → LLM → Tool
└── tools/
    └── registry.py   # execute 中的 Tool.Execute Span + parent_span 参数

tests/
└── test_tracing.py   # 33 个测试用例覆盖全部路径
```

## 组件详解

### 1. Span 数据结构

```python
# observability/trace.py
class Span:
    def __init__(self, name: str) -> None:
        self.name = name                     # 节点名称（如 "Turn-1", "Tool.Execute"）
        self.start_time: float = time.time() # Unix 时间戳
        self.end_time: float = 0.0           # 0 表示尚未结束
        self.duration_ms: int = 0            # end() 后计算
        self.attributes: dict[str, Any] = {} # 元数据（tool_name, arguments 等）
        self.children: list[Span] = []       # 子节点列表
        self.parent: Span | None = None      # 父节点引用（用于 end_span 恢复）
        self._lock = Lock()                  # 保护 children 和 attributes 的并发写入
```

关键方法：
- `end()`: 设置 `end_time` 并计算 `duration_ms`
- `add_attr(key, value)`: 线程安全地添加元数据
- `add_child(child)`: 线程安全地添加子节点
- `to_dict()`: 递归序列化为 JSON 字典（线程安全，加锁后拷贝 attributes）

### 2. start_span / end_span

```python
_current_span: ContextVar["Span | None"] = ContextVar("trace_current_span", default=None)

def start_span(name: str, parent_span: Span | None = None) -> Span:
    span = Span(name)
    # 优先使用显式传入的 parent_span（跨线程场景）
    # 否则从 ContextVar 中获取当前活跃的 Span
    parent = parent_span if parent_span is not None else _current_span.get()
    if parent is not None:
        parent.add_child(span)
        span.parent = parent
    _current_span.set(span)  # 设为当前线程的"活跃"Span
    return span

def end_span(span: Span) -> None:
    span.end()
    # 恢复 ContextVar 到父节点（而非清空）
    if _current_span.get() is span:
        _current_span.set(span.parent)
```

### 3. export_trace_to_file

```python
def export_trace_to_file(root_span: Span, work_dir: Path, session_id: str) -> str | None:
    trace_dir = work_dir / ".claw" / "traces"
    trace_dir.mkdir(parents=True, exist_ok=True)
    filename = f"trace_{session_id}_{int(time.time())}.json"
    filepath = trace_dir / filename

    data = root_span.to_dict()
    filepath.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return str(filepath)
```

### 4. 埋点位置

| 埋点位置 | Span 名称 | Attributes | 说明 |
|---------|-----------|------------|------|
| `run_once` 入口 | `Agent.Run` | SessionID, WorkDir | Root Span，try/finally 确保导出 |
| 每轮循环 | `Turn-N` | context_message_count | 记录发给模型的上下文消息数 |
| Thinking 阶段 | `LLM.Thinking` | — | 可选，enable_thinking=True 时存在 |
| Action 阶段 | `LLM.Action` | — | 每轮必有，记录模型推理耗时 |
| 工具执行 | `Tool.Execute` | tool_name, arguments, output_preview | 可并行，通过 parent_span 挂载 |
| 子 Agent | `Subagent.Run` | task_prompt | 子 Agent 的根 Span |
| Middleware 拦截 | Tool.Execute | intercepted, reject_reason | 被拦截的工具调用 |

### 5. 导出的 JSON 结构示例

```json
{
  "name": "Agent.Run",
  "start_time": "2026-06-18T19:00:00.000000",
  "end_time": "2026-06-18T19:00:14.000000",
  "duration_ms": 14000,
  "attributes": {
    "SessionID": "cli_session",
    "WorkDir": "/workspace"
  },
  "children": [
    {
      "name": "Turn-1",
      "duration_ms": 8000,
      "attributes": { "context_message_count": 2 },
      "children": [
        { "name": "LLM.Action", "duration_ms": 4500 },
        {
          "name": "Tool.Execute",
          "duration_ms": 1,
          "attributes": {
            "tool_name": "read_file",
            "arguments": "{\"path\": \"config.txt\"}",
            "output_preview": "{\"name\": \"tiny-claw\", \"version\": \"v1.0.0\"}..."
          }
        }
      ]
    },
    {
      "name": "Turn-2",
      "duration_ms": 6000,
      "attributes": { "context_message_count": 5 },
      "children": [
        { "name": "LLM.Action", "duration_ms": 5900 },
        { "name": "Tool.Execute", "duration_ms": 100, "attributes": { "tool_name": "bash" } }
      ]
    }
  ]
}
```

## 完整调用路径

```
1. engine.run_once(session)
   → root_span = start_span("Agent.Run")
   → root_span.add_attr("SessionID", session.session_id)

2. _run_once_impl()
   → turn_span = start_span("Turn-1")           ← 自动挂在 root 下
   → turn_span.add_attr("context_message_count", 5)

3. Thinking 阶段
   → think_span = start_span("LLM.Thinking")    ← 自动挂在 turn 下
   → provider.generate(...)
   → end_span(think_span)

4. Action 阶段
   → act_span = start_span("LLM.Action")        ← 自动挂在 turn 下
   → provider.generate(...)
   → end_span(act_span)

5. 并发执行工具
   → ThreadPoolExecutor:
       registry.execute(call, parent_span=turn_span)
         → tool_span = start_span("Tool.Execute", parent_span=turn_span)
         → tool.execute(arguments)
         → tool_span.add_attr("output_preview", output[:100])
         → end_span(tool_span)

6. end_span(turn_span)
7. 回到步骤 2，开始 Turn-2...

8. finally:
   end_span(root_span)
   export_trace_to_file(root_span, work_dir, session_id)
   → 生成 .claw/traces/trace_{session}_{timestamp}.json
```

## 验证方式

### MockProvider 测试（33 个用例）

```bash
python -m pytest tests/test_tracing.py -v
```

测试分为 8 个维度：

| 类 | 用例数 | 验证点 |
|----|:---:|------|
| TestSpanLifecycle | 4 | 创建、end()、duration_ms 计算、初始状态 |
| TestSpanHierarchy | 5 | ContextVar 自动传播、嵌套、同级 siblings、显式 parent_span、parent_span 优先级 |
| TestAttributes | 3 | add_attr、覆盖写入、多种类型 |
| TestConcurrency | 2 | 500 子节点并发安全、1000 属性并发安全 |
| TestSerialization | 6 | to_dict 基本结构、attributes 输出、children 递归、嵌套树、未结束 span、ISO 时间格式 |
| TestExport | 5 | 文件创建、目录自动创建、合法 JSON、文件名含 session_id、错误处理 |
| TestEndToEnd | 3 | Engine 生成 trace 文件、树结构验证、Tool.Execute 记录 |
| TestEdgeCases | 5 | 双重 end、end_span 恢复 parent、非当前 span 的 end、独立根节点、已结束 span 加属性 |

### 真实模型测试

```bash
python -m tiny_claw --provider deepseek \
  --prompt "用 bash 执行 date 命令，然后用 write_file 创建 result.txt"

# 任务结束后查看 trace 文件：
cat workspace/.claw/traces/trace_*.json | python -m json.tool
```

预期 trace 树中可以看到：
- `Turn-1` 下有两个并行的 `Tool.Execute`（bash 和 write_file），时间区间重叠
- `LLM.Action` 耗时占总耗时的 80%+（瓶颈在网络推理，不在本地执行）
- `context_message_count` 逐轮增长

## Trace 的诊断价值

通过这份 JSON 树状日志，可以精准诊断 Agent 的所有行为：

1. **并发加速验证**：并行工具调用的 `Tool.Execute` 节点时间区间重叠，耗时取最慢者的值
2. **模型"自我加戏"审计**：模型自发调用了额外的验证工具（如 `bash(ls)` 检查文件是否写入成功），这在 Trace 中一目了然
3. **性能瓶颈定位**：`duration_ms` 清晰区分了 LLM 推理耗时 vs 工具执行耗时，指导调优方向
4. **幻觉审查**：`arguments` 属性记录了模型传给工具的原始参数，`context_message_count` 记录了每轮的上下文长度

## 局限性

1. **ContextVar 跨线程不传播**：Python < 3.12 的 `ThreadPoolExecutor` 不会复制 ContextVar。当前通过 `parent_span` 参数显式传递解决，但这要求所有接收 `parent_span` 的调用链都配合修改。

2. **Trace 文件可能很大**：长时间运行的任务（几十轮、上百个工具调用）会产生几 MB 的 JSON 文件。当前没有采样或截断机制。`output_preview` 限制了工具输出的长度（100 字符），但 `arguments` 没有限制。

3. **无实时流式输出**：Trace 只在任务结束后一次性导出。如果任务中途崩溃，根 Span 的 `try/finally` 仍会导出，但如果你 kill -9 杀进程，trace 就丢失了。

4. **无可视化**：输出是原始 JSON，需要人眼阅读或用 `python -m json.tool` 格式化。没有集成 Jaeger/Zipkin 等可视化看板。

5. **无跨 Agent 追踪**：主 Agent 和子 Agent 的 Trace 是独立的树。子 Agent 的 `Subagent.Run` 是主 Agent 树的一个节点，但子 Agent 内部的详细 Trace 不会自动合并到主树中。

## 演进方向

### 1. Trace 文件大小控制

在 `to_dict()` 中增加 `output_preview` 的长度限制，对 `arguments` 也做截断：

```python
span.add_attr("arguments", _truncate(str(call.arguments), 200))
```

### 2. 实时 Trace 流

在 `add_attr()` 时同步写入 JSONL 文件，实现"边跑边记录"。即使进程崩溃，已写入的 Trace 不会丢失。

### 3. OpenTelemetry 集成

将 Span 转换为 OTel 格式，上报到 Jaeger/Zipkin，实现浏览器中的甘特图可视化：

```python
from opentelemetry import trace
tracer = trace.get_tracer("tiny-claw")
with tracer.start_as_current_span("Agent.Run") as span:
    span.set_attribute("SessionID", session.session_id)
```

### 4. 跨 Agent 分布式追踪

为子 Agent 的 Trace 注入 `trace_id` 和 `parent_span_id`，将多棵独立的 Span 树拼接为一张 DAG（有向无环图）。

### 5. Trace 与 CostTracker 联动

在 `LLM.Action` Span 中自动注入 Token 消耗（从 `resp.usage` 中获取），实现"每个 Span 都能看到它花了多少钱"。

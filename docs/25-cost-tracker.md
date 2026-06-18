# 25｜CostTracker：无侵入式 API 成本与耗时追踪

## 问题

Agent 投入生产后，老板会问三个问题：

1. **为什么这个月的大模型费用这么高？** ——你无法回答，因为你根本不知道哪一轮对话花了多少钱。
2. **到底是哪个任务消耗了最多 Token？** ——你无法回答，因为成本数据分散在每次 API 调用的返回值里，没有被收集。
3. **Agent 每次回复都要等 30 秒，到底是网络慢还是推理慢？** ——你无法回答，因为你没有记录每次 API 调用的耗时。

传统做法是在每次调用 API 前后手动写计费代码：

```python
start = time.time()
resp = llm.generate(...)
cost = calculate(resp.usage)
print(f"耗时: {time.time()-start}s, 花费: {cost}")
```

这种写法的致命缺陷是**代码侵入性太强**。如果系统有 10 个地方调用了 `generate()`（主循环、子 Agent、Thinking 阶段……），就得复制 10 次计费代码。而且如果有人忘了加，那段调用就成了"隐形消费"。

## 解决方案

在 Provider 层实现**装饰器模式（Decorator）**：`CostTracker` 包裹真实的 `LLMProvider`，对 Engine 完全透明。

```
                    ┌─────────────────────────────────────────────┐
                    │  CostTracker（装饰器）                       │
                    │                                             │
Engine ──调用──>     │  1. 记录 start_time                        │
                    │  2. 调用 real_provider.generate()           │
                    │  3. 计算 latency = now - start              │
                    │  4. 提取 resp.usage (prompt/completion tk)  │
                    │  5. 计算 cost = (input*price + output*price)│
                    │  6. session.record_usage(prompt, comp, cost)│
                    │  7. 返回 resp（原封不动）                     │
                    └─────────────────────────────────────────────┘
                         │
                         ▼
                    real_provider.generate()  ← 真正的网络请求
```

### 核心设计原则

1. **零侵入**：Engine 完全不知道自己被监控了。CostTracker 实现了与 LLMProvider 相同的 `generate()` 签名（鸭子类型），可以被无缝注入到任何使用 Provider 的地方。

2. **装饰器模式**：CostTracker 内部持有一个"真正的" Provider 引用。调用链是 `Engine → CostTracker.generate() → real.generate()`。Engine 不需要任何修改。

3. **Session 级账单**：每次 API 调用的 Token 消耗通过 `session.record_usage()` 线程安全地累加到 Session。飞书模式下每个聊天有独立 Session，账单自然隔离。

4. **错误时只记耗时不计费**：如果 Provider 抛出网络异常，CostTracker 只记录这次失败的耗时（用于性能分析），不计入成本，然后原样抛出异常。

## Python 模块映射

```
src/tiny_claw/
├── schema/
│   └── message.py              # Message 增加 usage: Usage | None 字段
├── session/
│   └── session.py              # Session 增加 total_prompt_tokens / total_completion_tokens / total_cost_cny + record_usage()
├── observability/
│   └── __init__.py             # CostTracker 装饰器 + PRICING_MODEL 计费表
├── provider/
│   ├── openai_compatible.py    # 返回时提取 response.usage
│   ├── anthropic_provider.py   # 返回时提取 response.usage
│   └── mock.py                 # 返回模拟的 Usage 数据
└── cli.py                      # _build_engine() 中用 CostTracker 包裹 Provider

tests/
└── test_cost_tracker.py        # 19 个测试用例覆盖全部路径
```

## 组件详解

### 1. Usage 数据结构

大模型 API 在返回结果中附带 Token 消耗的元数据。我们需要一个数据结构接住它：

```python
# schema/message.py
@dataclass(slots=True)
class Usage:
    """记录单次大模型 API 调用的 Token 消耗。"""
    prompt_tokens: int = 0       # 输入 Token 数（系统提示 + 历史 + 当前消息）
    completion_tokens: int = 0   # 输出 Token 数（模型回复 + 工具调用 JSON）
```

`Message` dataclass 中新增 `usage: Usage | None = None` 字段。只有 Assistant 角色的消息（即模型回复）才有 Usage。

### 2. Session 账单字段

Session 需要记住自己"这辈子"一共花了多少钱：

```python
# session/session.py
@dataclass(slots=True)
class Session:
    session_id: str
    work_dir: Path
    # 成本追踪字段
    total_prompt_tokens: int = 0
    total_completion_tokens: int = 0
    total_cost_cny: float = 0.0

    def record_usage(self, prompt: int, completion: int, cost: float) -> None:
        """由 CostTracker 调用，线程安全地累加账单。"""
        with self._lock:
            self.total_prompt_tokens += prompt
            self.total_completion_tokens += completion
            self.total_cost_cny += cost
```

### 3. Provider 中的 Usage 提取

每个 Provider 适配器需要在返回时从 API 响应中提取 Usage：

**OpenAI 兼容 Provider（DeepSeek / Qwen / 智谱）：**

```python
# provider/openai_compatible.py
response = self.client.chat.completions.create(**kwargs)
msg = _from_openai_message(response.choices[0].message)

if response.usage is not None:
    msg.usage = Usage(
        prompt_tokens=response.usage.prompt_tokens or 0,
        completion_tokens=response.usage.completion_tokens or 0,
    )
return msg
```

**Anthropic Provider（Claude）：**

```python
# provider/anthropic_provider.py
response = self.client.messages.create(**kwargs)
msg = _from_anthropic_response(response)

if response.usage is not None:
    msg.usage = Usage(
        prompt_tokens=getattr(response.usage, "input_tokens", 0) or 0,
        completion_tokens=getattr(response.usage, "output_tokens", 0) or 0,
    )
return msg
```

注意：Anthropic 的字段名是 `input_tokens` / `output_tokens`，OpenAI 兼容的是 `prompt_tokens` / `completion_tokens`。

### 4. CostTracker 装饰器

这是核心组件。完整实现：

```python
# observability/__init__.py
class CostTracker:
    def __init__(self, next_provider, model_name="", session=None):
        self._next = next_provider      # 真正的 Provider
        self._model = model_name        # 用于查询 PRICING_MODEL
        self._session = session         # 用于累加账单

    def generate(self, messages, available_tools, tool_choice="auto"):
        # 1. 记录请求发起的时刻
        start = time.perf_counter()

        # 2. 调用真实的底层大模型（可能抛异常）
        try:
            resp = self._next.generate(messages, available_tools, tool_choice)
        except Exception:
            latency = time.perf_counter() - start
            logger.warning("[Tracker] API 调用失败 | 耗时: %.3fs", latency)
            raise  # 原样抛出，不吞掉异常

        # 3. 计算耗时
        latency = time.perf_counter() - start

        # 4. 解析 Token 并计算成本
        if resp.usage is not None:
            prompt_tk = resp.usage.prompt_tokens
            completion_tk = resp.usage.completion_tokens
            cost = self._calc_cost(prompt_tk, completion_tk)

            logger.info("[Tracker] API 调用完成 | 耗时: %.3fs | 输入: %d tk | 输出: %d tk | 花费: %.6f 元",
                        latency, prompt_tk, completion_tk, cost)

            # 5. 累加到 Session 账单
            if self._session is not None:
                self._session.record_usage(prompt_tk, completion_tk, cost)
        else:
            logger.info("[Tracker] API 调用完成，但未返回 Usage 数据 | 耗时: %.3fs", latency)

        return resp  # 原封不动返回，Engine 无感知

    def _calc_cost(self, prompt_tokens, completion_tokens):
        """根据 PRICING_MODEL 计算本次调用的人民币花费。"""
        prices = PRICING_MODEL.get(self._model)
        if prices is None:
            return 0.0
        return (prompt_tokens * prices["input"] + completion_tokens * prices["output"]) / 1_000_000.0
```

### 5. PRICING_MODEL 计费表

维护不同模型的计费标准（人民币/百万 Token）：

```python
PRICING_MODEL = {
    "glm-4.5-air":              {"input": 1.0,   "output": 1.0},
    "glm-4-flash":              {"input": 0.01,  "output": 0.01},
    "glm-4-plus":               {"input": 5.0,   "output": 5.0},
    "qwen-turbo":               {"input": 0.3,   "output": 0.6},
    "qwen-plus":                {"input": 0.8,   "output": 2.0},
    "qwen-max":                 {"input": 2.4,   "output": 9.6},
    "deepseek-chat":            {"input": 1.0,   "output": 2.0},
    "deepseek-reasoner":        {"input": 4.0,   "output": 16.0},
    "minimax-abab6.5s":         {"input": 0.5,   "output": 1.0},
    "claude-sonnet-4-20250514": {"input": 21.0,  "output": 105.0},
    "claude-opus-4-20250514":   {"input": 105.0, "output": 525.0},
}
```

多数模型的 output 单价 >= input 单价，因为输出 Token 的生成成本更高。

### 6. CLI 组装

```python
# cli.py 的 _build_engine()
real_provider = create_provider(args.provider, args.model)

session = Session(session_id=session_id, work_dir=work_dir)

# 用 CostTracker 将真实 Provider 包裹起来
tracked_provider = CostTracker(real_provider, model_name=args.model, session=session)

# Engine 毫不知情——它以为自己拿到的是一个普通的 Provider
engine = AgentEngine(provider=tracked_provider, ...)
```

飞书模式下，Factory 模式会为每个聊天动态创建独立的 Session + CostTracker：

```python
def engine_factory(session):
    tracked = CostTracker(real_provider, model_name, session)
    return AgentEngine(tracked, registry, ...)
```

## 完整调用路径

```
1. _build_engine()
   → real_provider = create_provider("deepseek")
   → session = Session("cli_session", work_dir)
   → tracked = CostTracker(real_provider, "deepseek-chat", session)
   → engine = AgentEngine(tracked, ...)    ← Engine 持有的是 CostTracker

2. engine.run_once(session)
   → provider.generate(context, tools)     ← 实际调用的是 CostTracker.generate()
     → CostTracker 记录 start_time
     → real_provider.generate()            ← 真正的网络请求
     → API 返回 {usage: {prompt_tokens: 500, completion_tokens: 100}}
     → CostTracker 提取 Usage
     → 计算 cost = (500*1.0 + 100*2.0) / 1M = 0.0007 元
     → session.record_usage(500, 100, 0.0007)
     → 日志: [Tracker] API 调用完成 | 耗时: 1.5s | 输入: 500 tk | 输出: 100 tk | 花费: 0.000700 元
     → 返回 resp（原封不动）

3. 任务结束后查询 Session 账单
   → session.total_prompt_tokens    # 本次会话累计输入 Token
   → session.total_completion_tokens # 本次会话累计输出 Token
   → session.total_cost_cny         # 本次会话累计花费（元）
```

## 验证方式

### MockProvider 测试（19 个用例）

```bash
python -m pytest tests/test_cost_tracker.py -v
```

测试分为 7 个维度：

| 类 | 用例 | 验证点 |
|----|------|--------|
| TestDecoratorTransparency | test_implements_generate_protocol | CostTracker 有 generate 方法 |
| | test_returns_message | 返回 Message 对象 |
| | test_passthrough_content | 不修改 Message 内容 |
| TestUsageExtraction | test_mock_provider_returns_usage | MockProvider 返回 Usage |
| | test_tracker_extracts_usage | 正确提取 Token 数据 |
| | test_cost_calculation_with_known_model | 已知模型成本精确计算 |
| | test_cost_zero_for_unknown_model | 未知模型成本为 0 |
| | test_cost_accumulates_across_calls | 多次调用成本累加 |
| TestSessionBilling | test_record_usage_thread_safe | 10 线程并发累加无竞态 |
| | test_no_session_does_not_crash | session=None 不崩溃 |
| | test_session_record_usage_independence | 不同 Session 账单独立 |
| TestPricingModel | test_contains_common_models | 包含主流模型 |
| | test_all_entries_have_input_output | 每个条目有 input/output |
| TestErrorHandling | test_provider_exception_propagates | 异常原样抛出 |
| | test_no_cost_on_error | 异常时不计入成本 |
| TestEndToEnd | test_engine_with_tracker | Engine + Tracker 完整链路 |
| | test_tracker_with_subagent | 主 Agent + 子 Agent 成本合计 |
| TestPricingModelCompleteness | test_input_output_are_numeric | 价格是数字 |
| | test_output_usually_more_expensive | output >= input 的模型占多数 |

### 真实模型测试

```bash
# DeepSeek（最便宜的模型之一）
python -m tiny_claw --provider deepseek --prompt "用 bash 执行 date 命令查看时间"
```

预期终端输出：

```
[Tracker] API 调用完成 | 耗时: 1.523s | 输入: 396 tk | 输出: 43 tk | 花费: 0.000482 元
[Tracker] 当前会话 (cli_session) 累计花费: 0.000482 元
...
[Tracker] API 调用完成 | 耗时: 1.205s | 输入: 433 tk | 输出: 76 tk | 花费: 0.000585 元
[Tracker] 当前会话 (cli_session) 累计花费: 0.001067 元
```

注意输入 Token 从 396 增长到 433——因为第二轮多了上一轮 bash 执行结果的上下文。

## 局限性

1. **只能追踪 LLM 调用耗时**：CostTracker 只记录 `generate()` 的耗时（网络推理时间），无法捕获工具在本地的物理执行耗时（如 `bash` 执行一个需要编译 5 分钟的项目）。如果需要追踪工具执行耗时，需要在 Registry 的 Middleware 层实现。

2. **成本依赖 PRICING_MODEL 准确性**：模型定价经常调整，PRICING_MODEL 是硬编码的。如果价格过期，成本计算会失准。未来可接入第三方 API（如 OpenRouter 的定价接口）动态获取。

3. **无法区分主 Agent 和子 Agent 的成本**：子 Agent 的 Token 消耗通过同一个 Provider 传递，最终计入父 Session 的账单。如果需要独立的子 Agent 账单，需要为子 Agent 创建独立的 CostTracker（见演进方向）。

4. **无历史趋势分析**：Session 只记录累计值，不记录每次调用的明细。无法回答"哪一轮花了最多 Token"。未来可将每次调用的 Usage + 耗时写入结构化日志，支持事后分析。

## 演进方向

### 1. 子 Agent 成本分离

为子 Agent 创建独立的 CostTracker，实现"主 Agent 花了多少、子 Agent 花了多少"的分离账单。

### 2. 工具执行耗时追踪

在 Registry 的 Middleware 层增加一个计时拦截器，记录每个工具调用的本地物理执行耗时。

### 3. 结构化成本日志

将每次 API 调用的 Usage、耗时、模型名写入 JSONL 文件（`work_dir/.claw/cost_log.jsonl`），支持事后趋势分析和可视化。

### 4. 动态定价

接入第三方 API 动态获取模型定价，或支持用户在 `.claw/pricing.yaml` 中自定义价格覆盖。

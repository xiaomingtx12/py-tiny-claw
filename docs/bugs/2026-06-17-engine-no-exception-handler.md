# Bug：Provider 异常导致 Engine 整体崩溃

| 字段 | 值 |
|------|------|
| **发现日期** | 2026-06-17 |
| **发现人** | 用户实测（DeepSeek 400）+ Claude 排查 |
| **严重度** | 🟡 中（用户体验差，但不像协议层 bug 那样"协议对了就不会再炸"）|
| **影响范围** | 任何 Provider 抛错的场景（网络错误 / 上游 4xx 5xx / 协议层 bug）|
| **首次出错场景** | DeepSeek 400 后**进程崩溃退出**（实际只需要 retry 一次就能继续）|
| **相关 bug** | [2026-06-17-tool-message-role.md](2026-06-17-tool-message-role.md) 是触发本 bug 的根因之一 |

## 症状

[src/tiny_claw/engine/loop.py](src/tiny_claw/engine/loop.py) 旧版 Thinking/Action 阶段：

```python
thinking = self.thinking_stage.run(protected_for_thinking)  # 没 try/except
...
response = self.provider.generate(protected_for_action, available_tools)  # 没 try/except
```

**任何 Provider 异常都会让进程崩溃**：

| 触发场景 | 实际表现 |
|---------|---------|
| 网络断开 | `requests.ConnectionError` 直接冒到顶层 |
| 上游 4xx / 5xx | `openai.BadRequestError` 崩 |
| API Key 错误 | `openai.AuthenticationError` 崩 |
| Provider 临时限流 | 崩，等下次重试可能就好 |

**用户体验**：一次偶然的 Provider 错误**就杀掉整个 Agent**。本来这种错误是**可恢复的**——把异常信息告诉模型，模型可以调整策略重试。

## 复现步骤

```python
# 任意能抛 Provider 异常的场景，例如：
class FailingProvider(LLMProvider):
    def generate(self, messages, available_tools):
        raise RuntimeError("Provider 模拟失败：网络错误")

engine = AgentEngine(provider=FailingProvider(), registry=...)
engine.run_once(session, reporter=...)
# → 进程直接崩，RuntimeError 冒到 main()
```

**真实场景复现**（用 DeepSeek + Role.USER bug 触发）：

```bash
python main.py --provider deepseek --prompt "..." --dir /tmp/perm-test
# 拒绝后 → DeepSeek 400 → 进程崩
```

## 根因

[src/tiny_claw/engine/loop.py:104,115](src/tiny_claw/engine/loop.py) 的 `provider.generate` / `thinking_stage.run` 调用**没有 try/except**。任何异常都会冒到 `main()` 的调用栈，Python 默认行为是打印 traceback + 退出码 1。

更深层原因：**"happy path 写得很开心，error path 完全没设计"**——这在初版代码里很常见，但**没经过生产验证就发现不了**。

## 修复

[src/tiny_claw/engine/loop.py:99-145](src/tiny_claw/engine/loop.py) Thinking/Action 两处加 try/except：

```python
try:
    thinking = self.thinking_stage.run(protected_for_thinking)
except Exception as exc:
    print(f"[引擎] 第 {turn} 轮：Thinking 阶段异常 {type(exc).__name__}: {exc}")
    session.append(
        Message(
            role=Role.SYSTEM,
            content=f"[系统告警] Thinking 阶段失败：{type(exc).__name__}: {exc}。"
                    f"请重试或调整策略继续。",
        )
    )
    continue
```

策略：异常 → 写一条 `role=SYSTEM` 的 `[系统告警]` 消息到 session → `continue` 进入下一轮 → 模型看到错误 → 调整策略重试。

**为什么不直接 retry Provider**：Provider 异常可能持续（API Key 错误），不能盲目重试。**让模型看到错误并自主决策**更鲁棒（模型可以决定"重试" / "换工具" / "向用户报告"）。

## 教训

1. **任何外部调用都要 try/except**。Provider / 网络 / 第三方 SDK 都不能假设 100% 可用。
2. **error path 比 happy path 重要**。happy path 跑通不代表"系统鲁棒"——一个偶然错误就会让用户体验崩。
3. **不要让进程"死得很惨"**。Agent 类应用的核心价值是"能持续对话"——一次网络抖动让整个对话消失是糟糕体验。

## 回归测试

[tests/test_engine.py](tests/test_engine.py) 应该加：

```python
def test_engine_survives_provider_exception():
    """回归测试：Provider 抛错时 Engine 不应崩溃，要写 [系统告警] 进 session 让模型继续。"""
    class FailingProvider(LLMProvider):
        def __init__(self):
            self._idx = 0
        def generate(self, msgs, tools):
            self._idx += 1
            if self._idx == 1:
                raise RuntimeError("Provider 模拟失败：网络错误")
            return Message(role=Role.ASSISTANT, content="ok 收到错误")

    engine = AgentEngine(provider=FailingProvider(), registry=ToolRegistry(), enable_thinking=False)
    session = Session(session_id="err", work_dir=tmp_path)
    session.append(Message(role=Role.USER, content="x"))

    # 不应抛异常
    engine.run_once(session, reporter=NoopReporter())

    # session 末尾应该有 [系统告警] 消息
    last = session._history[-1]
    assert last.role == Role.SYSTEM
    assert "[系统告警]" in last.content
```

## 相关 bug

- [2026-06-17-tool-message-role.md](2026-06-17-tool-message-role.md) —— 修完本 bug 后，Provider 抛 400 时 Engine 仍会崩；那个 bug 是**触发本 bug 复现**的根因。两个 bug 修完才真正"安全"。

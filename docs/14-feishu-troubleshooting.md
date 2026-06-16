# 14｜飞书集成问题排查与修复

## 概述

本文档记录 py-tiny-claw 接入飞书 WebSocket 长连接模式后遇到的两个关键问题及其解决方案。

## 问题一：飞书 3 秒超时导致消息无法回复

### 现象

控制台日志显示引擎正常运行并完成任务，但飞书客户端收不到任何回复消息。

### 根因

飞书 WebSocket SDK 的事件回调有 **3 秒超时限制**。消息到达后，SDK 同步调用 `_on_message` 回调，如果回调在 3 秒内未返回，飞书认为消息投递失败，后续通过 API 发送的回复消息也不会被关联到原始消息上。

之前的代码在 `_on_message` 中同步调用 `self._engine.run()`：

```python
def _on_message(self, data):
    ...
    self._engine.run(text, reporter=reporter)  # 阻塞 30-90 秒
```

引擎一次完整运行包括 Thinking（约 18s）+ 多轮 Action（每轮约 9s），总计远超 3 秒。

### 修复

将引擎运行从回调线程中剥离，消息到达后立即返回，引擎在后台线程执行：

```python
def _on_message(self, data):
    ...
    self._executor.submit(self._run_engine, reporter, text, chat_id)
    # 毫秒级返回，飞书认为投递成功

def _run_engine(self, reporter, text, chat_id):
    self._engine.run(text, reporter=reporter)  # 后台线程，不受 3 秒限制
```

### 引入的新问题

直接 `submit` 到线程池会带来：

1. **消息乱序**：用户快速发两条消息，两个任务并发跑，无法保证先发的先回复
2. **并发冲突**：同一会话的两个 `engine.run()` 同时执行可能产生状态竞争
3. **无取消机制**：旧任务还在跑时新消息无法中断它

## 问题二：消息乱序与并发冲突

### 修复：会话级排队机制

引入 `_SessionQueue`，每个 `chat_id` 对应一个独立的消息队列：

```
_on_message 收到消息
  │
  ├─ 获取 chat_id 对应的 _SessionQueue
  ├─ enqueue(reporter, text) → 消息放入 Queue
  │
  ├─ 如果当前没有任务在跑 (_running=False)
  │   └─ 标记 _running=True，启动 _run_loop
  │       └─ 循环从 Queue 取消息 → engine.run() → 取下一条
  │           └─ Queue 空了 → _running=False → 线程退出
  │
  └─ 如果已有任务在跑 (_running=True)
      └─ 直接返回，当前任务结束后 _run_loop 自动取下一项
```

关键设计：

| 特性 | 实现 |
|------|------|
| 同会话串行 | 同一 chat_id 的消息按到达顺序依次处理 |
| 跨会话并行 | 不同 chat_id 各自独立排队，互不阻塞 |
| 线程按需退出 | 队列清空后线程自动结束，不堆积空闲线程 |
| 超时兜底 | `Queue.get(timeout=120)` 防止线程在无消息时永远阻塞 |

## 问题三：中间轮次的过程性文字被推送给用户

### 现象

用户问"你能创建 skill 吗"，飞书中看到的回复是"我需要先了解一下当前工作区的结构，看看技能文件应该存放在哪里。"，而不是最终的完整回答。

### 根因

模型在 ReAct 循环的**每一轮**都会产出 `content` 字段：

```
第 1 轮 Action：content = "我需要先了解一下当前工作区的结构..."
  → reporter.on_message() → 飞书发送 ← 用户看到这个

第 2 轮 Action：content = "能。让我先检查一下技能系统的存储位置。"
  → reporter.on_message() → 飞书又发一条

...

第 8 轮 Action：content = "能。在当前工作区中..."（最终回答，无 tool_calls）
  → reporter.on_message() → 飞书再发一条
```

`FeishuReporter.on_message()` 每条都发送，用户看到的是第一条中间消息。而 `TerminalReporter` 在控制台打印了所有轮次的内容，所以控制台看起来正常。

### 修复

只在最终轮（无工具调用）时才推送消息给用户：

```python
# 修改前 (loop.py)
if response.content:
    reporter.on_message(response.content)

# 修改后
if response.content:
    if not response.tool_calls:  # 仅最终回复推送给用户
        reporter.on_message(response.content)
```

判断依据：当模型不再调用工具时（`tool_calls` 为空），说明任务已完成，此时的 `content` 才是最终回答。中间轮次的 `content` 是过程性总结，只记录到控制台日志即可。

## 涉及文件

| `src/tiny_claw/reporter/feishu_bot.py` | 新增 `_SessionQueue` 类、`ThreadPoolExecutor`、会话级排队 |
| `src/tiny_claw/engine/loop.py` | 1. `on_message` 仅在无 tool_calls 时调用<br>2. 新增 `print(f"[回答] {response.content}")` 方便本地观察最终回答 |

## 验证方式

### 1. 单元测试

```bash
uv run python -m pytest tests/test_engine.py tests/test_provider.py -v
```

所有 43 个测试通过，引擎核心逻辑不受影响。

### 2. 飞书集成测试

```bash
.venv\Scripts\python.exe main.py --mode feishu-ws --provider openai-compatible
```

在飞书中发送消息，验证：
- 回复消息能正常显示（不再被 3 秒超时阻断）
- 连续发送多条消息，回复按顺序到达
- 中间过程性文字不出现在飞书中，只有最终回答

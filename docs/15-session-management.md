# 15｜会话管理：Session 物理隔离与 Working Memory

## 概述

本文档对应 ref_docs/11，实现多端并发场景下的 Session 物理隔离与 Working Memory 截断机制。

## 背景

在此之前，引擎每次运行都是"从零开始"的 One-shot 模式，存在以下问题：

1. **无会话记忆**：每次运行都是全新开始，无法进行连续对话
2. **无并发隔离**：飞书等场景下，不同群聊的消息共用同一上下文，导致大模型"精神分裂"
3. **无边界控制**：长程任务中对话历史滚雪球，导致 Token 超限、响应超时

解决方案：引入 `Session`（会话）层，实现：
- 物理隔离：每个会话拥有独立的历史消息队列
- 工作记忆：发送给模型时只截取最近 N 条消息
- 并发安全：通过读写锁保证多线程下的线程安全

## 架构设计

### 分层架构

```
┌─────────────────────────────────────────────────┐
│  Session Manager (全局单例)                      │
│  ├── session_id_1 → Session A (work_dir=/tmp/a) │
│  ├── session_id_2 → Session B (work_dir=/tmp/b) │
│  └── ...                                        │
└─────────────────────────────────────────────────┘
                          ↓
┌─────────────────────────────────────────────────┐
│  Session 内部                                    │
│  ├── history: [Message, Message, ...]           │
│  ├── GetWorkingMemory(limit)  → 截取最近 N 条  │
│  └── Append(msgs)         → 线程安全追加        │
└─────────────────────────────────────────────────┘
                          ↓
┌─────────────────────────────────────────────────┐
│  AgentEngine.Run(session, reporter)             │
│  System Prompt + Working Memory → 发给模型      │
└─────────────────────────────────────────────────┘
```

### 目录结构变更

```
src/tiny_claw/
├── session/
│   ├── __init__.py
│   └── session.py       # Session、SessionManager（独立顶层包）
├── engine/
│   ├── __init__.py
│   └── loop.py          # AgentEngine（不再持有 Session 定义）
└── ...
```

注意：`from tiny_claw.engine import Session` 仍保持向后兼容，由 `engine/__init__.py` 重导出。

## 实现细节

---

### 1. 并发安全设计：为什么需要锁？

在飞书 WebSocket、Webhook 等真实场景中，**同一个会话可能在极短时间内收到多条消息**，或者**不同线程同时读写同一个 Session 的历史消息**。如果没有锁保护，会发生经典的并发问题：

#### 问题一：竞态条件（Race Condition）
```
时间线：
线程 A 读取 history = [M1, M2, M3]
线程 B 读取 history = [M1, M2, M3]    ← 读的是相同的快照
线程 A 追加 M4 → 写入 [M1, M2, M3, M4]
线程 B 追加 M5 → 写入 [M1, M2, M3, M5]  ← M4 被覆盖丢失！
```

并发写入时，后写入的线程覆盖了先写入的结果，导致消息丢失。

#### 问题二：脏读（Dirty Read）
```
线程 A 正在执行 append(M4):
  1. 把 M4 写入到 _history 列表
  2. ← 切换到线程 B
  3. 线程 B 读取 history → 拿到了 M4，但 updated_at 还是旧的
  4. ← 切换回线程 A
  5. 更新 updated_at = now()

结果：读取到了"半成品"状态，历史数据与时间戳不一致
```

---

### 2. 读写锁（RLock）的工作原理

我们使用 Python 的 `threading.RLock`（可重入互斥锁）来保证并发安全：

```python
from threading import RLock

class Session:
    def __init__(self):
        self._lock = RLock()  # 每个 Session 有自己独立的锁
        self._history: list[Message] = []
```

#### 为什么用 RLock 而不是普通 Lock？

| 特性 | 普通 Lock | RLock（可重入锁） |
|------|-----------|------------------|
| 同一线程连续 acquire() 2 次 | ❌ 死锁 | ✅ 正常，需要对应 release() 2 次 |
| 性能 | 略好 | 基本相同 |
| 适用场景 | 简单互斥 | 复杂调用链、递归、方法间嵌套加锁 |

为什么我们需要可重入？因为未来可能在一个已加锁的方法内部调用另一个也需要加锁的方法：
```python
def batch_append(self, msgs):
    with self._lock:  # 第一次加锁
        for msg in msgs:
            self.append(msg)  # append 内部再次加锁 → 普通 Lock 会死锁！
```

#### 加锁时机：写操作需要互斥，读操作也需要保护

```python
def append(self, *msgs: Message) -> None:
    """线程安全追加消息"""
    with self._lock:  # ← 进入时自动 acquire
        self._history.extend(msgs)  # 临界区：修改共享数据
        self.updated_at = datetime.now()
    # ← 退出 with 块时自动 release

def get_working_memory(self, limit: int = 6) -> list[Message]:
    """线程安全读取工作记忆"""
    with self._lock:  # ← 读操作也需要加锁！
        if len(self._history) <= limit:
            return list(self._history)  # 返回 copy，防止外部修改
        return list(self._history[-limit:])
```

**读操作也必须加锁的三个理由**：
1. Python 的 `list.extend()` 虽然在 CPython 层面是原子的（GIL 保护），但 `_history` 和 `updated_at` 是两个独立变量，它们的**一致性无法由 GIL 保证**
2. `get_working_memory` 内部的 `len()` + slice 操作中间可能被线程切换打断，读到写入一半的数据
3. 返回 `list(...)` 而不是原列表引用，防止调用方意外修改内部状态

---

### 3. SessionManager 的双层锁架构

`SessionManager` 作为全局单例，管理所有会话，本身也需要锁保护：

```python
class SessionManager:
    def __init__(self):
        self._sessions: dict[str, Session] = {}
        self._lock = RLock()  # 第一层锁：保护 sessions 字典
    
    def get_or_create(self, session_id: str, work_dir: Path) -> Session:
        with self._lock:  # ← 字典读写互斥
            if session_id in self._sessions:
                return self._sessions[session_id]
            sess = Session(session_id=session_id, work_dir=work_dir)
            self._sessions[session_id] = sess
            return sess
```

这是**双层锁（Two-Level Locking）架构**：

```
┌───────────────────────────────────────────────────────┐
│   GlobalSessionMgr._lock  → 保护 sessions 字典读写   │
└──────────────────────┬────────────────────────────────┘
                       │
     ┌─────────────────┼─────────────────┐
     ▼                 ▼                 ▼
SessionA._lock   SessionB._lock   SessionC._lock
  (保护A的历史)   (保护B的历史)   (保护C的历史)
```

#### 锁粒度设计原则
- ❌ **不用全局锁**保护所有 Session（否则 1000 个群聊只能串行处理，性能太差）
- ✅ **每个 Session 独立锁**：不同群聊并行不悖，互不阻塞
- ✅ **获取 Session 时才竞争全局锁**，而且竞争时间极短（只是一次字典查找）

---

### 4. 飞书 Bot 的排队机制与锁的配合

飞书场景下，同一个群可能一秒收到多条消息。如果不加控制，多个线程同时 `run_once()` 同一个 Session：

```python
# 错误的并发模型：不加排队
收到消息 A → 提交线程池
收到消息 B → 提交线程池
收到消息 C → 提交线程池
    ↓
三个线程同时竞争 Session._lock → 只有一个能跑，其他两个等待
    ↓
浪费线程资源，而且消息可能乱序执行
```

**解决方案：每 chat 独立队列 + 串行执行**：

```
消息 A → 入队 chat_001 → 检测无活跃线程 → 启动 Worker 线程
                                                        ↓
                                                  拿到 Session._lock
                                                        ↓
                                                  执行 engine.run_once()
                                                        ↓
                                                  检查队列，取下一条消息
消息 B → 入队 chat_001 → 已有线程在跑 → 不新起线程

消息 C → 入群 chat_002 → 检测无活跃线程 → 独立启动 Worker 线程
```

设计要点：
1. **单 chat 串行**：同一群聊的消息按顺序处理，不会并发执行同一个 Session
2. **跨 chat 并行**：不同群聊并行不悖，各自竞争自己的 Session 锁
3. **排队 + 锁双重保护**：即使线程池调度乱序，Session 级别的锁是最后一道防线

---

### 5. Session 实体数据结构

```python
@dataclass(slots=True)
class Session:
    session_id: str           # 会话唯一标识，如 "feishu_chat_oc123456"
    work_dir: Path            # 该会话绑定的工作目录
    created_at: datetime      # 会话创建时间
    updated_at: datetime      # 最后一次消息追加时间
    _history: list[Message]   # 完整历史消息（内部字段）
    _lock: RLock              # 可重入互斥锁（保护 _history 和 updated_at）
```

关键方法：

| 方法 | 职责 |
|------|------|
| `append(*msgs)` | 线程安全追加消息，原子更新 `updated_at` |
| `get_working_memory(limit=6)` | 从后往前截取最近 `limit` 条，自动处理孤儿 ToolResult |

---

### 6. Working Memory 截断的边缘情况处理

截断时如果第一条消息是孤儿 ToolResult（即对应的 Assistant ToolCall 被截断了），必须丢弃这条 ToolResult，否则模型 API 会报 400 Bad Request：

```python
while len(result) > 0:
    first = result[0]
    if first.role == Role.USER and first.tool_call_id is not None:
        result = result[1:]  # 丢弃孤儿工具响应
    else:
        break
```

---

### 7. AgentEngine 重构

**改动前**：
```python
def run(self, user_prompt: str, reporter=None) -> list[Message]:
    messages = [
        Message(role=SYSTEM, content=self._composer.build()),
        Message(role=USER, content=user_prompt),
    ]
    # 每次都从零开始，无记忆
```

**改动后**：
```python
def run(self, session: Session, reporter=None) -> None:
    """引擎不再接收 user_prompt，而是从 session 中恢复完整上下文。"""
    system_msg = self._composer.build(session.work_dir)
    working_memory = session.get_working_memory(limit=6)

    context_history = [system_msg] + working_memory
    # ReAct 循环...
    # 每轮结束后将 Thinking、Action、ToolResult 全部 append 回 session
```

核心变更点：
- 引擎不再持有 `work_dir`，`work_dir` 跟随 Session
- 引擎不再持有 `composer`，每次 run 根据 Session 的 `work_dir` 动态创建
- 用户输入在调用 `run()` 之前先 `session.append(Message(role=USER, content=prompt))`

## 验证方式

### 1. 单元测试

```bash
uv run python -m pytest tests/test_engine.py -v -k "session"
```

新增测试覆盖：

| 测试 | 验证内容 |
|------|---------|
| `test_session_append_messages` | 追加消息后 history 正确更新 |
| `test_session_get_working_memory_no_truncate` | 历史不足 limit 时全量返回 |
| `test_session_get_working_memory_truncate` | 历史超过 limit 时从后往前截取 |
| `test_session_get_working_memory_drops_orphan_tool_result` | 截断首条是孤儿 ToolResult 时自动丢弃 |
| `test_session_manager_get_or_create` | 同 ID 返回同一实例，不同 ID 隔离 |
| `test_session_isolated_history` | 不同 Session 的历史物理隔离 |

### 2. CLI Smoke Test

```bash
# 启动 CLI
uv run claw --prompt "第一轮对话" --dir /tmp/test
```

### 3. 飞书集成测试

```bash
uv run main.py --mode feishu-ws --provider mock
```

在飞书中同时从两个不同群聊发消息，验证：
- 两个群聊的对话上下文完全隔离
- 长程对话超过 6 轮后，早期对话会被截断遗忘

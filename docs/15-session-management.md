# 15｜会话管理：Session 物理隔离与 Working Memory

## 问题

引擎每次运行都是"从零开始"的 One-shot 模式，存在以下问题：

1. **无会话记忆**：每次运行都是全新开始，无法进行连续对话
2. **无并发隔离**：飞书等场景下，不同群聊的消息共用同一上下文，导致大模型"精神分裂"
3. **无边界控制**：长程任务中对话历史滚雪球，导致 Token 超限、响应超时

## 解决方案

引入 `Session`（会话）层：

- **物理隔离**：每个会话拥有独立的历史消息队列
- **工作记忆**：发送给模型时只截取最近 N 条消息
- **并发安全**：通过读写锁保证多线程下的线程安全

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

使用 Python 的 `threading.RLock`（可重入互斥锁）来保证并发安全：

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

为什么需要可重入？因为未来可能在一个已加锁的方法内部调用另一个也需要加锁的方法：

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

截断时如果第一条消息是孤儿 ToolResult（即对应的 Assistant ToolCall 被截断了），必须丢弃这条 ToolResult，
否则模型 API 会报 400 Bad Request。

OpenAI 协议要求 `role=tool` 必须紧跟一条带 `tool_calls` 的 `assistant` 消息，否则 DeepSeek / OpenAI
等 Provider 会拒绝请求并报：

```text
Messages with role 'tool' must be a response to a preceding message with 'tool_calls'
```

```python
while len(result) > 0:
    first = result[0]
    # 孤儿工具响应：角色是 USER 或 TOOL 且带 tool_call_id
    # 兼容 Role.USER 是因为老的 Session 持久化数据可能用旧 role；
    # 新代码全部用 Role.TOOL（参考 bugs/2026-06-17-tool-message-role.md）
    if first.tool_call_id is not None and first.role in (Role.USER, Role.TOOL):
        result = result[1:]  # 丢弃孤儿工具响应
    else:
        break
```

**实现历史**：
- 旧实现只检测 `Role.USER`（当时 `ToolResult.role == Role.USER`）
- 2026-06-17 协议 bug 修复把 `ToolResult.role` 改成 `Role.TOOL`，但 working_memory 孤儿检测**没同步更新**
- 2026-06-18 长会话触发 400 死循环 → 修复同时覆盖两个 role

完整复盘见 [bugs/2026-06-18-working-memory-orphan-detect.md](bugs/2026-06-18-working-memory-orphan-detect.md)。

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

#### 7.1 重构遗留：`context_history` 语义变化与 Two-Stage 改造

重构 commit `4330853` 把"全量累加器" `messages` 拆成了**两个不同的 list**：

| 旧（累加器） | 新（拆分） | 语义 |
|---|---|---|
| `messages: list[Message]` | `context_history: list[Message]` | **本轮** Provider 调用的输入快照 |
| （同一 list） | `Session._history: list[Message]` | **跨轮次** 持久化累加器 |

旧版 `messages.append(thinking)` 是把 thinking **加到累加器末尾**——这是 Two-Stage 设计
必需的"全量历史"行为。新版 `context_history` 每轮**重新构造** = `[system_msg] + working_memory`，
不再是累加器。

**重构时的失误**（commit 4330853 机械复制旧模式）：

```python
session.append(thinking)        # ✅ 正确：thinking 持久化到 Session
context_history.append(thinking)  # ✅ 教程原意：thinking 喂回本轮 Action
session.append(response)        # ✅ 正确：response 持久化
context_history.append(response)  # ❌ 死代码：本轮没 Provider 消费，下轮从 Session 拉
```

重构者把"两处 append"机械复制了一遍，但**只对了一半**：
- `context_history.append(thinking)` **应该**保留——这是 Two-Stage 设计核心价值
  （ref_docs/11、ref_docs/12 的 Go 版教程就是这么写的）
- `context_history.append(response)` **是死代码**——本轮后续没 Provider 调用消费它
  （action 返回后只做 Python 判断 + 工具执行 + 写 session；下轮 working_memory 会从
  session 拉取）

**为什么 thinking 必须喂回 Action**：

ref_docs/11 第 276 行原文：
> "把它追加到当前这一轮的临时上下文中，**供 Action 阶段使用**"

Two-Stage 设计的核心价值是**让 Action 阶段看到 thinking 的规划内容**——工具调用的
准确性依赖于此。

**为什么 DeepSeek / Qwen 上要 strip_dsml**：

Go 版教程用智谱 GLM / Claude 等**原生支持 thinking 协议**的模型，content 里**没有**伪
tool_call 字符串（`<｜｜DSML｜｜invoke name="bash">...`）——直接喂回 Action 没问题。

py-tiny-claw 用 DeepSeek / Qwen 等**没有 thinking 协议**的模型，OpenAI 兼容接口下
content 里**会**写 DSML 字符串——**协议层 hack**。直接喂回 Action 会污染：

1. 模型看到上一条 Assistant 自述（"我打算调 bash"）→ 误判"对话已完成"
2. Action 返回 `content=""` + `tool_calls=[]` → 用户收不到

**修复**：
- `context_history.append(thinking)` **保留**（教程原意）
- ThinkingStage 后处理 `strip_dsml(content)` 剥掉 DSML 标记（**解决协议层 hack 污染**）
- `context_history.append(response)` **删除**（死代码 + 同样是机械复制的死代码）

#### 7.2 类似的"重构遗留"风险点

未来做类似拆分时，**对称的 `session.append + context_history.append`** 不一定都正确。
判断标准：

| 消息类型 | 该 append 到哪 |
|---|---|
| thinking | `session` + `context_history`（本轮 Action 阶段需要看到清洗后的 content）|
| action（response with tool_calls）| `session` only（死代码——本轮没 Provider 消费，下轮从 Session 拉）|
| tool result | `session` only（每轮从 Session 重新构造 working_memory 自动拉取）|
| plan hint（Thinking → Action 传递）| 临时变量 `action_context`（只在本轮 Action Provider 调用用）|

**判断原则**：**这条消息是否需要在"本轮接下来的 Provider 调用"里出现**。如果是，append
到 `context_history`；如果只是"跨轮次记忆"，append `session` only。

**已清理的死代码**：

- ❌ `context_history.append(response)` — commit 4330853 引入，2026-06-18 清理
  （验证：78 个测试全过，确认没破坏任何行为）

如果未来发现确实需要在本轮"加塞"消息给 LLM（不通过 Session），用**临时变量**而不是
append `context_history`（参考 `action_context` 模式）。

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
| `test_get_working_memory_drops_orphan_tool_result_with_role_tool` | 截断首条是 `Role.TOOL` 孤儿时自动丢弃（2026-06-18 新增）|
| `test_get_working_memory_drops_orphan_tool_result_with_role_user` | 兼容老数据：`Role.USER + tool_call_id` 也算孤儿（2026-06-18 新增）|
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

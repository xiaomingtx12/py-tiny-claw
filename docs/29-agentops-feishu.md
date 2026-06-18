# 29｜AgentOps 飞书：生产级 ChatOps 与人工审批

## 问题

CLI 模式适合开发者本地使用，但线上系统的问题需要远端服务器排查。我们不能每次 SSH 登录到服务器敲命令行唤醒 Agent。

更严肃的问题是，生产服务器上绝对不能容忍 Agent 毫无约束地执行 `bash`。如果它为了清理磁盘空间自作主张执行了 `rm -rf /var/log/*`，或者为了让配置生效直接重启了核心业务进程，那将是一场灾难。

因此，在工业级的 Harness Engineering 中，**ChatOps（对话驱动运维）+ Human-in-the-loop（人工审批拦截）** 才是 Agent 的落地形态。

## 解决方案

将 Agent 剥离终端，以后台服务接入飞书，实现：
- **ChatOps**：在飞书群里指挥 Agent 排查日志
- **Human-in-the-loop**：危险操作弹出审批卡片，人类点按钮决定放行/拒绝
- **Factory 模式**：每个飞书聊天独立创建 Engine，保证账单隔离

### 并发安全架构

```
飞书用户 A ──> FeishuBot ──> _SessionQueue(chat_A)
                                └── session_A + Factory(session_A) → Engine_A + CostTracker_A

飞书用户 B ──> FeishuBot ──> _SessionQueue(chat_B)
                                └── session_B + Factory(session_B) → Engine_B + CostTracker_B
```

每个 chat 拥有独立的 Session + Engine（带专属 CostTracker），互不干扰。消息通过 `_SessionQueue` 串行处理，防止并发读写 Session。

### 工厂模式

FeishuBot 的构造函数同时支持两种模式：

```python
# 模式 1：传入 Engine 实例（向后兼容，适合测试）
bot = FeishuBot(engine, work_dir)

# 模式 2：传入工厂函数（生产推荐，每个 chat 独立 Engine）
def engine_factory(session):
    tracked = CostTracker(real_provider, model_name, session)
    return AgentEngine(tracked, registry, ...)
bot = FeishuBot(engine_factory, work_dir)
```

FeishuBot 通过 `callable(engine_or_factory) and not hasattr(engine_or_factory, "run_once")` 判断传入的是工厂还是实例。

## Python 模块映射

```
src/tiny_claw/
├── reporter/
│   ├── feishu_bot.py        # FeishuBot（Webhook + WebSocket + 工厂模式）
│   ├── feishu_reporter.py   # StreamingFeishuReporter（流式输出到飞书）
│   └── base.py              # Reporter 协议
├── human_in_the_loop/
│   ├── approval.py          # ApprovalManager（审批中枢）
│   ├── middleware.py         # MiddlewareChain（判定链）
│   ├── permissions.py       # PermissionsConfig（规则匹配）
│   └── human_channel.py     # HumanChannel 抽象
└── cli.py                   # --mode feishu / feishu-ws 入口
```

## 组件详解

### 1. FeishuBot 工厂模式

```python
class FeishuBot:
    def __init__(self, engine_or_factory, work_dir):
        self._work_dir = work_dir
        self._chat_queues: dict[str, _SessionQueue] = {}

        # 判断是 factory 还是 engine
        if callable(engine_or_factory) and not hasattr(engine_or_factory, "run_once"):
            self._factory = engine_or_factory
            self._engine = None
        else:
            self._factory = None
            self._engine = engine_or_factory
```

收到消息时动态创建或复用 Engine：

```python
def _on_message(self, data):
    chat_id = data.event.message.chat_id

    # 每个 chat 独立的 Session 队列
    queue = self._chat_queues.setdefault(chat_id, _SessionQueue(chat_id, self._work_dir))

    # 工厂模式：每个 chat 动态创建 Engine（带隔离的 CostTracker）
    if self._factory is not None:
        engine = self._factory(queue.session)
    else:
        engine = self._engine

    self._executor.submit(queue.enqueue, engine, reporter, text)
```

### 2. _SessionQueue 串行处理

每个 chat 拥有一个队列，保证消息串行处理：

```python
class _SessionQueue:
    def __init__(self, session_id, work_dir):
        self.session = Session(session_id, work_dir)
        self._queue = Queue()

    def enqueue(self, engine, reporter, text):
        self._queue.put((reporter, text))
        # 如果没有正在运行的任务，启动处理循环
        self._run_loop(engine)

    def _run_loop(self, engine):
        while True:
            reporter, text = self._queue.get(timeout=120)  # 2 分钟超时
            self.session.append(Message(USER, text))
            engine.run_once(self.session, reporter=reporter)
            reporter.finish()
```

### 3. 审批流程

```
Agent 调用 bash("nginx -s reload")
  → registry.execute(call)
  → MiddlewareChain.evaluate(call)
    → is_dangerous_command("bash", {"command": "nginx -s reload"})
      → 匹配 nginx\s+-s 黑名单
      → 返回 PermissionAction.ASK
  → ApprovalManager.wait_for_approval(call)
    → 阻塞当前协程
    → HumanChannel.send_approval_request(task_id, tool_name, args)
      → 飞书发送交互卡片（含"批准"/"拒绝"按钮）
  → ... 等待人类操作 ...

  → 人类点击"批准"
    → _on_card_action(data)
      → GlobalApprovalMgr.resolve(task_id, True, "飞书卡片审批通过")
        → event.set() 唤醒协程
  → 放行执行

  → 人类点击"拒绝"
    → GlobalApprovalMgr.resolve(task_id, False, "飞书卡片审批被拒")
    → 返回 ToolResult(is_error=True, "人类拒绝：...")
    → Agent 看到拒绝理由，调整策略
```

### 4. 两种运行模式

| 模式 | 命令 | 特点 |
|------|------|------|
| **Webhook** | `--mode feishu --port 48080` | 飞书推送事件到你的 HTTP 端口，需要公网 IP 或 ngrok |
| **WebSocket** | `--mode feishu-ws` | 主动连接飞书服务器，无需公网 IP，推荐开发/测试用 |

## 验证方式

### CLI 模式测试审批（无需飞书）

```bash
python -m tiny_claw --provider mock --approval --prompt "执行 bash 删除文件"
# Agent 调用 bash("rm ...") 时会被 Middleware 拦截
# 终端显示审批提示，输入 approve/reject
```

### 真实飞书测试

```bash
# 设置环境变量
export FEISHU_APP_ID=cli_xxx
export FEISHU_APP_SECRET=xxx
export DEEPSEEK_API_KEY=xxx

# 准备靶机环境
mkdir -p workspace
cat > workspace/nginx.conf << 'EOF'
server {
    listen 80;
    server_name localhost;
    locat / {                ← 故意写错 location
        proxy_pass http://backend;
    }
}
EOF
yes '2026/04/24 [info] client connected' | head -n 2000 > workspace/error.log
echo '2026/04/24 [emerg] unknown directive "locat" in nginx.conf:5' >> workspace/error.log

# 启动
python -m tiny_claw --mode feishu-ws --provider deepseek --dir ./workspace

# 在飞书群里发送：
# "帮我去服务器工作区排查为什么 Nginx 起不来，并尝试修复"
```

预期交互流程：
1. Agent 读取 `error.log` → 发现 "unknown directive locat"
2. Agent 读取 `nginx.conf` → 发现 `locat` 应为 `location`
3. Agent 调用 `edit_file` → **Middleware 拦截** → 飞书弹审批卡片
4. 人类点"批准" → Agent 执行修复
5. Agent 调用 `bash("nginx -s reload")` → **Middleware 拦截** → 再次审批
6. 人类点"拒绝" → Agent 收到拒绝理由，汇报"修复已完成但未生效，需要手动 reload"

## 设计决策

**Q: 为什么每个 chat 需要独立的 Session？**

不同用户/群聊的任务完全不同。如果共享 Session，A 的对话历史会污染 B 的上下文。独立 Session 天然实现了记忆隔离和成本隔离。

**Q: 为什么用 _SessionQueue 串行处理？**

飞书消息可能快速连续到达（用户连续发了 3 条消息）。如果并发执行 `run_once`，会同时读写同一个 Session 的 `_history`，导致数据竞争。队列串行化保证了安全。

**Q: Factory 模式比直接传 Engine 好在哪？**

直接传 Engine 时，所有 chat 共享同一个 CostTracker，账单无法按用户隔离。Factory 模式为每个 chat 创建独立的 CostTracker → Session，账单自然隔离。

## 局限性

1. **全局 HumanChannel 竞态**：`set_current_human_channel()` 是全局操作。并发消息可能互相覆盖。需要改为 ContextVar 或 Session 级别的 channel。
2. **_seen_ids 无限增长**：消息去重集合在超过 10000 条时直接清空，可能造成重复处理。应改为 LRU 或时间窗口。
3. **无消息长度限制**：飞书消息有长度限制，长回复会被截断。需要实现自动分段发送。
4. **审批超时固定 5 分钟**：无法按工具类型或风险级别配置不同的超时时间。

## 演进方向

### 1. ContextVar 级别的 HumanChannel

将 HumanChannel 绑定到每次请求的 ContextVar，而非全局变量，彻底消除并发竞态。

### 2. 意图拦截过滤器

不是所有飞书消息都需要唤醒 Agent。增加前置过滤器，只有包含 `@机器人` 或明确意图的消息才触发 Main Loop。

### 3. 流式审批卡片

将审批卡片改为实时更新的进度卡片，Agent 的每一步操作都实时反映在卡片上。

### 4. 多群多工作区

支持不同飞书群绑定不同的工作区目录，实现"前端群 → 前端项目"、"后端群 → 后端项目"的自然映射。

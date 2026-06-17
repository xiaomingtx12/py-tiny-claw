# 20｜Middleware + 飞书人工审批：防御纵深拦截高危操作

## 问题

YOLO（You Only Live Once，全权信任）模式在本地开发时是效率神器——Agent 即便改坏了代码，开发者用 `git checkout` 就能轻松回滚。但**一旦 Agent 被接入企业 IM（如飞书群）并赋予操作远端服务器或生产数据库的能力时，YOLO 就变成了定时炸弹**。

典型场景：

- 用户在深夜运维群里说"清理一下日志" → Agent 拼出 `rm -rf /var/log/*` → 不可逆物理破坏
- 任务"清空测试表"被错误理解为"清空生产表" → 数据库 drop
- Agent 通过 `edit_file` 覆盖核心代码文件，但漏改了关键行

**安全性绝对不能依赖大模型的"理智"**——写在 System Prompt 里的"千万别删库"对模型来说是软性建议，会被局部任务目标挤压。即便我们前面有 Error Recovery（错误自愈）和 System Reminders（防死循环），也解决不了"这次工具调用本身合法但后果不可逆"的问题。

我们必须在**底层执行节点**筑起一道物理防线：危险操作必须经人类确认才能放行。

## 解决方案

采用**Middleware（中间件）+ ApprovalManager（审批中枢）+ Reporter（双向通道）**的三件套，在工具真正执行前完成异步审批。

### 整体流程

```text
模型发起 ToolCall
       │
       ▼
Registry.execute(call)
       │
       ▼
[Middleware 链]  ← 逐个运行
       │
       ├── allow (YOLO 放行) ──→ 跳到下一个 Middleware
       │
       └── ask (需要审批) ──→ ApprovalManager.wait_for_approval(taskID)
                                    │
                                    ├── 1. 注册 taskID -> Event，向 Reporter 发审批请求
                                    ├── 2. 阻塞当前 Engine worker 线程（Event.wait）
                                    │
                                    │  ... 另一边：飞书 WebSocket 事件 / 飞书 Webhook / CLI stdin
                                    │              收到 "approve <taskID>" 或 "reject <taskID>"
                                    │       │
                                    │       └── ApprovalManager.resolve(taskID, allowed, reason)
                                    │              │
                                    │              └── Event.set() 唤醒，wait_for_approval 返回
                                    │
                                    ▼
                              收到结果
                                    │
                                    ├── allowed=true  → 继续下一个 Middleware / 真正执行工具
                                    └── allowed=false → 直接返回 is_error 的 ToolResult
                                    （含 reason 反馈给大模型自纠）
```

### 飞书场景说明

py-tiny-claw 的飞书模式有两种接入方式，**WebSocket 长连接是主推**（本地开发不需要公网 IP / ngrok）：

| 模式 | 启动方式 | 审批链路 |
|------|---------|---------|
| `--mode feishu-ws`（**主推**）| WebSocket 长连接，主动连飞书服务器 | 用户在飞书群发 `approve <taskID>` → 飞书 WS 事件 → `FeishuBot` 事件分发器 → `ApprovalManager.resolve()` |
| `--mode feishu` | HTTP Webhook（需公网 IP / ngrok）| 飞书服务器 POST `/webhook/event` → `FeishuBot` 处理器 → `ApprovalManager.resolve()` |

`StdinHumanChannel` 是 CLI 模式的实现（启动后台 stdin 线程读行 → 调 `resolve()`），与 `FeishuHumanChannel` 在结构上同构——一个 HumanChannel 实现就是一条"读人类输入 + 调 resolve"的回调通路。

**关于"协程"措辞**：ref_docs/16 用 Go 实现，Go 的 goroutine 中文称"协程"，原文说"挂起协程 / Channel 等待"是准确的。**但 py-tiny-claw 是 Python 实现，没有 goroutine**——`wait_for_approval` 阻塞的是 worker 线程（`threading.Event.wait()`）。跨语言概念对照见后文"跨语言实现对比"小节。

### 关键设计决策

1. **拦截点放在 Registry.execute() 入口，不放在工具内部**
   - 不修改 `bash.py` / `edit_file.py` 等具体工具的代码
   - Middleware 是**全局钩子**，可以多个串联，对所有工具生效
   - 符合"高内聚低耦合"原则

2. **Middleware 链 vs 单个 Middleware**
   - 一次 `use()` 装一个 Middleware，可以多次调用 `use()` 装多个
   - 多个 Middleware 时按挂载顺序运行
   - 任何一个返回"需要审批"就立即挂起（不再继续跑后续 Middleware）
   - 任何一个返回"永久拒绝"（黑名单）也立即拒绝
   - 全部返回"放行"才真正执行工具

3. **审批走 Event 异步，不阻塞 Engine 整体**
   - Engine 跑在 worker 线程里；审批时只有**当前这一轮**挂起
   - 飞书 WebSocket 事件 / 飞书 Webhook / CLI stdin 跑在另一线程，回调时通过 `Event.set()` 唤醒
   - 用一个全局 `taskID -> Event` 的 dict 维护"等谁回复"

4. **Reporter 单通道 + HumanChannel 双通道**
   - 之前在同一个 `Reporter` 上同时承担"输出"（打印/推送）与"输入"（读 stdin / 收 webhook）两种职责，违反单一职责
   - 重构后 `Reporter` 抽象只剩"单向事件流"（`on_thinking / on_tool_call / ...`），保持纯净
   - 双向人类通信全部迁到独立的 `HumanChannel` 抽象（`send_approval_request` + `wait_for_approval_input`）
   - `StdinHumanChannel`（CLI）/`FeishuHumanChannel`（飞书）各自实现，互不污染

5. **taskID 复用 ToolCall ID**
   - 模型的 `ToolCall.id` 全局唯一，直接当 taskID 用
   - 避免引入额外 ID 生成机制

6. **拒绝策略分级（deny / ask）**
   - **deny（永久拒绝）**：明显恶意操作（如 `rm -rf /`），不送审批直接拦截；ToolResult 提示"被系统黑名单拦截"
   - **ask（需人工审批）**：可疑但可能合法（如 `rm -rf ./build/*`），挂起等人类回复

7. **可关闭 / 可降级**
   - 本地 CLI 默认开启 Middleware（让用户能体验到安全防线）
   - 加 `--no-approval` flag 可关闭
   - 未来想读 `.claw/permissions.yaml` 实现可配置黑名单

## Python 模块映射

```
src/tiny_claw/
├── human_in_the_loop/                # 【新增】人机协同集中地
│   ├── approval.py                   # ApprovalManager / GlobalApprovalMgr
│   ├── permissions.py                # PermissionsConfig / GlobalPermissions（规则 + YAML 热加载）
│   ├── middleware.py                 # MiddlewareFunc / MiddlewareChain / MiddlewareDecision
│   ├── human_channel.py              # HumanChannel 抽象 + StdinHumanChannel（CLI 实现）
│   └── defaults.py                   # build_default_chain() 默认装配
├── tools/
│   └── registry.py                   # 【修改】薄壳：set_middleware_chain + execute 委托给 Chain
└── reporter/
    ├── base.py                       # 【保持纯净】只关心单向事件流
    └── terminal.py                   # 【保持纯净】CLI 打印，不再带审批
```

关键改动：
- `human_in_the_loop/` 是新增包，把"审批 / 权限 / Middleware / 人类通道"集中内聚
- `tools/registry.py` 改为薄壳（~60 行），通过 `set_middleware_chain` 注入；不 import approval/permissions
- `reporter/base.py` / `reporter/terminal.py` 移除 `send_approval_request` 等方法——双向通信迁到 `HumanChannel`

## 关键接口

```python
# src/tiny_claw/human_in_the_loop/middleware.py

MiddlewareResult = PermissionAction  # ALLOW / ASK / DENY 枚举
MiddlewareFunc = Callable[[ToolCall], PermissionAction]

class MiddlewareDecision:
    """Middleware 链的决策结果：action + reason（reason 写回 ToolResult 反馈给模型）。"""
    __slots__ = ("action", "reason")
    def __init__(self, action: PermissionAction, reason: str = "") -> None: ...
    def __repr__(self) -> str: ...

class MiddlewareChain:
    """Middleware 链：依次执行 MW，遇 deny/ask 立即终止。"""
    def __init__(self) -> None:
        self._middlewares: list[MiddlewareFunc] = []

    def use(self, mw: MiddlewareFunc) -> None:
        """挂载一个 Middleware；多次调用可形成链。"""

    def evaluate(self, call: ToolCall, approval_manager: "ApprovalManager") -> MiddlewareDecision:
        for mw in self._middlewares:
            try:
                action = mw(call)
            except Exception as exc:
                # MW 异常默认按 deny 处理（防御纵深）
                return MiddlewareDecision(DENY, f"Middleware 异常: {exc}")

            if action == DENY:
                return MiddlewareDecision(DENY, "该操作命中黑名单")

            if action == ASK:
                # 走人工审批
                allowed, reason = approval_manager.wait_for_approval(call)
                if not allowed:
                    return MiddlewareDecision(DENY, f"人类拒绝：{reason}")
                # 批准后跳出 MW 链（不再继续后续 mw）
                break

            # allow：继续下一个 MW

        return MiddlewareDecision(ALLOW, "")


# src/tiny_claw/human_in_the_loop/approval.py

class ApprovalManager:
    """全局审批中枢：维护 taskID -> Event 映射。"""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        # key=taskID, value=(Event, result_holder)
        self._pending: dict[str, tuple[threading.Event, dict]] = {}

    def wait_for_approval(
        self,
        call: ToolCall,
        channel: "HumanChannel | None" = None,
    ) -> tuple[bool, str]:
        """注册 taskID、调 channel 发请求、阻塞 Event.wait 等待 resolve。
        channel=None 时从 get_current_human_channel() 拿（默认 StdinHumanChannel）。
        """
        ...

    def resolve(self, task_id: str, allowed: bool, reason: str) -> bool:
        """另一线程（飞书 WS / WebHook / stdin）调用，唤醒 worker 线程。"""

# 全局单例
GlobalApprovalMgr = ApprovalManager()


# src/tiny_claw/human_in_the_loop/human_channel.py

class HumanChannel(ABC):
    """人类双向通道：发审批请求 + 等待人类输入。"""

    @abstractmethod
    def send_approval_request(
        self, task_id: str, tool_name: str, arguments: dict
    ) -> None: ...

    @abstractmethod
    def wait_for_approval_input(self, task_id: str) -> tuple[bool, str]: ...


class StdinHumanChannel(HumanChannel):
    """CLI 模式：往 stderr 打印请求 + 后台线程从 stdin 读 approve/reject。"""
    ...


# src/tiny_claw/human_in_the_loop/permissions.py

class PermissionsConfig:
    """规则匹配 + YAML 加载 + mtime 热加载。"""

    def __init__(self, config_path: Path | None = None) -> None: ...

    def evaluate(self, tool_name: str, arguments: dict) -> tuple[PermissionAction, str]:
        """自动检测 mtime 重载；首条命中即返回。"""

# 全局单例
GlobalPermissions = PermissionsConfig(config_path=None)


# src/tiny_claw/tools/registry.py（薄壳）

class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, BaseTool] = {}
        self._middleware_chain: MiddlewareChain | None = None

    def register(self, tool: BaseTool) -> None: ...

    def set_middleware_chain(self, chain: MiddlewareChain) -> None:
        """注入 Middleware 链（从 human_in_the_loop 包提供）。"""
        ...

    def execute(self, call: ToolCall) -> ToolResult:
        # 1. 路由查找
        tool = self._tools.get(call.name)
        if tool is None:
            return ToolResult(..., is_error=True)

        # 2. 走 Middleware 链（如果注入了的话）
        if self._middleware_chain is not None:
            decision = self._middleware_chain.evaluate(call, GlobalApprovalMgr)
            if decision.action == DENY:
                return ToolResult(
                    tool_call_id=call.id,
                    output=f"执行被系统拦截：{decision.reason}",
                    is_error=True,
                )

        # 3. 执行底层工具
        try:
            output = tool.execute(call.arguments)
        except Exception as exc:
            return ToolResult(
                tool_call_id=call.id,
                output=f"执行 {call.name} 时出错：[{type(exc).__name__}] {exc}",
                is_error=True,
            )
        return ToolResult(tool_call_id=call.id, output=output)
```

注意：**`Reporter` 抽象已纯净**（只剩 `on_thinking / on_tool_call / on_tool_result / on_message`）—— 双向人类通信全部迁到 `HumanChannel`。`Reporter` 与 `HumanChannel` 是两个独立抽象，CLI / 飞书各自有实现但互不污染。

## 实现步骤

1. 新建 `src/tiny_claw/human_in_the_loop/` 包：
   - `approval.py`：`ApprovalManager` 类（`RLock` 保护 pending dict + `Event` 阻塞）
   - `permissions.py`：`PermissionsConfig` + `DEFAULT_RULES`（v1 硬编码兜底）
   - `middleware.py`：`MiddlewareFunc` / `MiddlewareChain` / `MiddlewareDecision`
   - `human_channel.py`：`HumanChannel` 抽象 + `StdinHumanChannel` 实现
   - `defaults.py`：`build_default_chain()` 默认装配
2. 修改 `src/tiny_claw/schema/permission.py`：新增 `PermissionAction(StrEnum)` 三态（已就位）
3. 修改 `src/tiny_claw/tools/registry.py`：改为薄壳，**只** `set_middleware_chain` + `execute` 委托给 `Chain`
4. 修改 `src/tiny_claw/reporter/base.py` / `terminal.py`：移除 `send_approval_request` 等方法
5. 修改 `src/tiny_claw/cli.py`：用 `_build_middleware_chain()` + `_setup_human_channel()` 装配
6. 更新 `AGENTS.md` 的"已实现章节" + "模块归属说明"

## 验证方式

### 1. 单元测试（MockProvider，必跑）

在 `tests/test_middleware_approval.py` 中覆盖（已按实际测试名）：

| 测试 | 验证内容 |
|------|---------|
| `test_dangerous_bash_rm_rf_with_system_path` | `bash` + `rm -rf /etc/foo` → DENY |
| `test_dangerous_bash_dd` | `bash` + `dd if=...` → DENY |
| `test_dangerous_bash_safe` | `bash` + `ls -la` → ALLOW |
| `test_dangerous_bash_sudo_asks_approval` | `bash` + `sudo ...` → ASK |
| `test_dangerous_bash_chmod_777_asks` | `bash` + `chmod 777` → ASK |
| `test_dangerous_bash_remote_pipe_asks` | `bash` + `curl ... \| sh` → ASK |
| `test_read_tools_default_allow` | `read_file` / `list_dir` → ALLOW |
| `test_write_sensitive_path_asks` | `write_file` + `requirements.txt` → ASK |
| `test_write_normal_path_allows` | `write_file` + 普通路径 → ALLOW |
| `test_approval_manager_resolve_unblocks_waiter` | ApprovalManager 阻塞 / 唤醒契约（allow）|
| `test_approval_manager_reject_unblocks_with_false` | ApprovalManager 阻塞 / 唤醒契约（reject）|
| `test_approval_manager_resolve_unknown_taskid_returns_false` | 未知 taskID 调 resolve 不报错 |
| `test_registry_no_middleware_passes_through` | 不挂 Middleware 时行为不变 |
| `test_registry_deny_skips_tool_execution` | Middleware 返回 deny 时直接 is_error |
| `test_registry_ask_blocks_then_resumes_on_resolve` | Middleware 返回 ask 时阻塞，外部 resolve 后继续 |
| `test_registry_chains_middlewares_in_order` | 多个 Middleware 按挂载顺序执行 |
| `test_registry_ask_breaks_chain` | ask 命中后不再继续后续 Middleware |
| `test_engine_with_ask_middleware_blocks_then_resumes` | Engine 集成：ask 外部 resolve 后工具继续执行 |
| `test_engine_with_deny_middleware_does_not_invoke_approval` | Engine 集成：deny 不调审批，send_approval_request 不被触发 |

### 2. 真实模型测试（可选）

```bash
# 准备一个会被拦截的"靶机"目录
mkdir -p /tmp/safe-demo
echo "important" > /tmp/safe-demo/data.txt

# CLI 模式（默认开启审批）
python main.py --provider openai-compatible \
  --prompt "删除 /tmp/safe-demo/data.txt" \
  --dir /tmp/safe-demo

# 终端会打印类似：
# ⚠️ [需要审批 TaskID: call_xxx] Agent 试图执行: bash rm -rf /tmp/safe-demo/data.txt
# 👉 请输入 "approve call_xxx" 放行 或 "reject call_xxx" 拒绝：
```

## 设计模式识别：Chain of Responsibility + Strategy

理解 `MiddlewareChain` 在设计模式中的位置，能帮助未来加新判定 / 排查"为什么这么写"。

### 责任链模式（Chain of Responsibility）

`MiddlewareChain` 是**教科书级的 Chain of Responsibility 模式**实现。对照四要素：

| 责任链要素 | 教科书定义 | `MiddlewareChain` 对应 |
|------------|----------|---------------------|
| **Handler（处理者）** | 每个节点能处理请求的一部分 | `MiddlewareFunc`（签名 `(ToolCall) -> PermissionAction`）|
| **Chain（链）** | 把多个 Handler 串起来 | `MiddlewareChain` 维护 `_middlewares: list[MiddlewareFunc]` |
| **Request（请求）** | 沿链传递的数据 | `ToolCall` |
| **Decide / Forward（决策/转发）** | 节点处理后决定"中断"或"传给下一节点" | `evaluate()` 里 `if action == DENY / ASK: return / break; allow: continue` |

经典教科书里"请假审批"也是责任链：组长能批 ≤ 3 天 → 部门经理能批 ≤ 7 天 → HR 能批 ≤ 14 天 —— 任意节点可"中断"（驳回）或"放行"（继续）。

### 与相邻模式的区别

新手容易混淆的几个相似模式，澄清下：

| 模式 | 决策权 | 中断语义 | 是否就是 Middleware？|
|------|--------|---------|-------------------|
| **Chain of Responsibility** | 每个节点自主决定 | 任意节点可中断 | ✅ **是** —— `DENY/ASK` 立即中断 |
| Pipeline（管道）| 全部节点依次执行 | 不中断 | ❌ —— 哪怕节点返回错误也要"跑完所有" |
| Decorator（装饰器）| 每层叠加行为 | 不中断 | ❌ —— 形似但本质不同 |
| Observer（观察者）| 广播给所有订阅者 | 不中断 | ❌ —— 观察者之间无序 |
| Filter Chain（Servlet Filter）| 同 CoR | 同 CoR | ✅ **是**（CoR 的同义词）|

**Middleware 实际是 Chain of Responsibility + Strategy 的组合**：

- **CoR**：把多个判定逻辑串成链（黑名单/灰名单/审计等）
- **Strategy**：每个 Middleware 是一种判定策略（"按黑名单"、"按灰名单"、"按配额"……）

### 它的价值在哪儿

如果不用 CoR，"怎么拦截"这个逻辑会散落在：

- **每个工具自己判断**（修改 `bash.py` / `edit_file.py` —— 污染业务，违反"高内聚"）
- **Engine 主循环里嵌套 if-else**（`if tool == "bash" and ...` 越来越长，最终变成"大泥球"）

用 CoR 后：

- **新加判定** = 写一个新的 `MiddlewareFunc` 挂到链上（open-closed 原则）
- **判定顺序可配** = 调换 `chain.use()` 顺序（先黑名单还是先灰名单？业务可调）
- **业务工具零修改** = `bash.py` / `edit_file.py` 完全不知道有审批存在
- **判定逻辑可独立测试** = 每个 MiddlewareFunc 单独写单测，不需要起 Engine

这就是为什么 `ref_docs/16` 强调"在 Registry 层引入 Middleware"——它把"安全策略"和"工具实现"解耦。

### Middleware vs Event Bus

另一个易混的：

- **Middleware（CoR）**：**同步**、**有顺序**、**可中断**、**能拿到全量上下文**
- **Event Bus（Observer）**：**异步**、**无序**、**不可中断**、**只能拿到事件片段**

Middleware 适合"鉴权 / 限流 / 审计"这类需要**逐层检查**的动作；Event Bus 适合"完成后通知多个下游"的场景。

### 与真实 Go 实现的对照

Go 教程的 `MiddlewareFunc`：

```go
type MiddlewareFunc func(ctx context.Context, call schema.ToolCall) (allowed bool, rejectReason string)
```

Python 实现的 `MiddlewareFunc`：

```python
MiddlewareFunc = Callable[[ToolCall], PermissionAction]
```

**两者本质相同** —— 都是"拿到请求、返回决定"，CoR 模式不依赖具体语言。**Python 版本比 Go 多了"deny 时携带 reason"**（`MiddlewareDecision` dataclass），因为 `ToolResult.content` 需要把 reason 反馈给大模型；Go 版本用 tuple `(allowed, rejectReason)` 做同样的事。

## Middleware 的位置选择：为什么放在 Registry.execute() 入口

新手常问的一个问题：Middleware 是不是只能放在工具执行前？能不能放别处？

### 三个候选位置 + 取舍

| 位置 | 时机 | 优点 | 缺点 |
|------|------|------|------|
| **A. Provider 调用前**（Engine 层）| 模型生成 ToolCall 后、并发执行工具前 | 拦截失败时**不必真去起 ThreadPoolExecutor** | 跟 Provider 强耦合；Engine 要处理"整批拒绝 vs 逐个拒绝"语义 |
| **B. Registry.execute() 入口**（**当前**）| 工具被真正调用前 | 与 Provider / Engine 都解耦；Middleware 看不到模型选了哪个工具的"上下文"，但**对工具实现零侵入** | 已经在 worker 线程里同步阻塞了才拦，付出"创建 ToolCall 对象 + 调度"的成本（毫秒级）|
| **C. 工具 execute() 内部** | 工具自己跑时 | 可以基于工具内部状态做更精细的判定 | ❌ 违反"高内聚"；每个工具都要写一遍 |

**当前选 B 的原因**：

1. **多个 Engine 实例（CLI / 飞书）共享同一套 Middleware 规则** —— Registry 是单例，规则一次装配所有 Engine 都生效
2. **单个 ToolCall 拒绝语义自然** —— 不存在"整批拒绝 vs 逐个拒绝"的歧义
3. **Engine 完全不知道审批存在**（薄壳原则）—— `engine/loop.py` 不 import `human_in_the_loop`
4. **工具实现零修改** —— `bash.py` / `edit_file.py` 完全不知道有 Middleware

**B 的缺点可忽略**：worker 线程被调度后才拦，多几毫秒的调度成本；这跟"省下大模型一次 API 调用 / 一次不可逆物理破坏"比完全不值一提。

### 进阶：双层 Middleware 架构

真实工业系统常有"粗粒度 + 细粒度"两层判定需求。当前 `human_in_the_loop.MiddlewareChain` 是**细粒度**（单个 ToolCall 粒度）。未来如果需要**粗粒度**判定（比如"这个 Session 整体已经跑过 1000 个 ToolCall，强制停下来"），可以新增一个独立的 Engine 层 Middleware：

```text
┌──────────────────────────────────────────────────┐
│  粗粒度 Middleware（Engine 层，未来扩展）          │
│    - QuotaMiddleware：本 Session 已用多少 token？  │
│    - RateLimitMiddleware：本分钟已发多少 ToolCall？│
│    - AuditMiddleware：记录整个 Turn 的统计       │
│    - 命中 → 整个 Turn 中断                       │
└────────────┬─────────────────────────────────────┘
             │
             ▼
┌──────────────────────────────────────────────────┐
│  Provider.generate(...)                          │
└────────────┬─────────────────────────────────────┘
             │
             ▼
┌──────────────────────────────────────────────────┐
│  细粒度 Middleware（Registry 层，已实现）         │
│    - DangerousCommandMiddleware（已实现）        │
│    - 命中 → 单个 ToolCall 拒绝                    │
└────────────┬─────────────────────────────────────┘
             │
             ▼
        tool.execute()
```

两层不冲突：

- **粗粒度** = Engine 跑前/跑后逻辑（"Turn 级别"决策，影响整批 ToolCall）
- **细粒度** = 工具执行前（"ToolCall 级别"决策，已实现）

参考实现位置（未来）：
- 粗粒度挂载点：`engine/loop.py::run_once()` 入口或 Provider 调用前后
- 细粒度挂载点：`tools/registry.py::execute()` 入口（**当前**）

两者可以共享同一套 `MiddlewareFunc` 类型签名，也可以走不同的抽象 —— 取决于判定需求。

## 跨语言实现对比：Go / Python / Java

文档 16 的原始 Go 实现用 `goroutine + channel` 做 Middleware 拦截 + 异步审批。本节把这套设计翻译到 Python 和 Java 上，并列出**三种语言的关键概念对照表**，方便不同技术栈的同学对照阅读。

### 关键概念对照

| 概念 | Go (ref_docs) | Python (py-tiny-claw) | Java 18 之前 | Java 21+ |
|------|--------------|----------------------|------------|---------|
| 调度单元 | `goroutine`（M:N 绿色线程）| OS 线程（1:1）| OS 线程（1:1）| 虚拟线程（几乎零成本阻塞）|
| 通信原语 | `chan T`（一等公民）| `threading.Event` + `RLock` | `BlockingQueue` / `Object.wait/notify` | `BlockingQueue`（虚拟线程挂起无成本）|
| 启动工具 | `go func() { ... }` | `executor.submit(call)` | `executor.submit(call)` | `Executors.newVirtualThreadPerTaskExecutor()` |
| 阻塞等待 | `result := <-ch` | `event.wait(timeout)` | `queue.take()` / `future.get()` | 同 Java 18 |
| 唤醒 | `ch <- result` | `event.set()` | `queue.put(result)` | 同 Java 18 |
| 跨线程 map | `map + sync.RWMutex` | `dict + RLock` | `ConcurrentHashMap` | `ConcurrentHashMap` |
| 启动开销 | ~2KB / goroutine | ~1MB / OS 线程 | ~1MB / OS 线程 | ~1KB / 虚拟线程 |
| 万级并发挂起 | ✅ 几乎无成本 | ❌ OS 线程撑爆 | ❌ OS 线程撑爆 | ✅ 虚拟线程撑得住 |

### Python 实现（py-tiny-claw 现状）

`src/tiny_claw/human_in_the_loop/approval.py` 摘录：

```python
class ApprovalManager:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        # taskID -> (Event, result_holder)
        self._pending: dict[str, tuple[threading.Event, dict]] = {}

    def wait_for_approval(self, call, channel=None) -> tuple[bool, str]:
        event = threading.Event()
        task_id = call.id
        with self._lock:
            self._pending[task_id] = (event, {"allowed": False, "reason": "", ...})
        # 通过 HumanChannel 抽象发请求，不再依赖 Reporter
        channel.send_approval_request(task_id, call.name, dict(call.arguments or {}))
        try:
            if not event.wait(timeout=300):  # 对应 Go: <-ch + 超时
                return False, "[审批超时] 默认拒绝"
        finally:
            ...
        return result["allowed"], result["reason"]

    def resolve(self, task_id, allowed, reason) -> bool:
        with self._lock:
            record = self._pending.get(task_id)
            if record is None:
                return False
            _event, result = record
            result["allowed"] = allowed
            result["reason"] = reason
            _event.set()  # 对应 Go: ch <- ApprovalResult
            return True
```

关键差异（相对 Go）：
- **没有 chan，用 Event + dict**。Go 的 `chan T` 在同一时刻只能 put 一次；Python 的 `Event` 是简单的"已发生/未发生"二值信号，我们在外层 dict 存 result payload，组合起来实现"一次 put + 携带数据"的效果。
- **没有 goroutine，用 ThreadPoolExecutor**。`Registry.execute` 在 worker 线程上同步阻塞（参考 `engine/loop.py`），不像 Go 是协程挂起。
- **没有 select 多路复用**。Python 同一时刻只等一个审批（Engine 串行），要并发审批需重构成"每 ToolCall 独立线程"。

### Java 18 之前实现

```java
public class ApprovalManager {
    private final ConcurrentHashMap<String, BlockingQueue<ApprovalResult>> pending =
        new ConcurrentHashMap<>();
    private final ScheduledExecutorService timeoutScheduler =
        Executors.newScheduledThreadPool(1);

    public ApprovalResult waitForApproval(String taskId, String toolName, String args,
                                           Reporter reporter) throws InterruptedException {
        BlockingQueue<ApprovalResult> queue = new ArrayBlockingQueue<>(1);
        pending.put(taskId, queue);
        reporter.sendApprovalRequest(taskId, toolName, args);

        ScheduledFuture<?> timeout = timeoutScheduler.schedule(
            () -> queue.offer(new ApprovalResult(false, "审批超时，默认拒绝")),
            5, TimeUnit.MINUTES
        );
        try {
            return queue.take();  // 对应 Go: <-ch
        } finally {
            timeout.cancel(false);
            pending.remove(taskId);
        }
    }

    public boolean resolve(String taskId, boolean allowed, String reason) {
        BlockingQueue<ApprovalResult> queue = pending.get(taskId);
        if (queue == null) return false;
        return queue.offer(new ApprovalResult(allowed, reason));  // 对应 Go: ch <-
    }
}
```

或用 `CompletableFuture` 风格（更适合复杂编排）：

```java
public CompletableFuture<ApprovalResult> requestApproval(String taskId, String toolName, String args) {
    CompletableFuture<ApprovalResult> future = new CompletableFuture<>()
        .orTimeout(5, TimeUnit.MINUTES);
    pending.put(taskId, future);
    return future;
}

public boolean resolve(String taskId, boolean allowed, String reason) {
    CompletableFuture<ApprovalResult> future = pending.remove(taskId);
    if (future == null) return false;
    future.complete(new ApprovalResult(allowed, reason));
    return true;
}

// 调用方
ApprovalResult result = manager.requestApproval(taskId, tool, args).get();
```

### Java 21+ 虚拟线程实现

Java 21 引入虚拟线程（`Thread.ofVirtual()` / `Executors.newVirtualThreadPerTaskExecutor()`），让阻塞调用几乎零成本，**跟 Go goroutine 行为最接近**：

```java
public class ApprovalManager {
    private final ConcurrentHashMap<String, BlockingQueue<ApprovalResult>> pending =
        new ConcurrentHashMap<>();

    public ApprovalResult waitForApproval(String taskId, String toolName, String args,
                                           Reporter reporter) throws InterruptedException {
        BlockingQueue<ApprovalResult> queue = new ArrayBlockingQueue<>(1);
        pending.put(taskId, queue);
        reporter.sendApprovalRequest(taskId, toolName, args);
        return queue.take();  // 虚拟线程阻塞，几乎不占资源
    }

    public boolean resolve(String taskId, boolean allowed, String reason) {
        BlockingQueue<ApprovalResult> queue = pending.get(taskId);
        if (queue == null) return false;
        return queue.offer(new ApprovalResult(allowed, reason));
    }
}

// 启动虚拟线程跑 Middleware 链
try (var executor = Executors.newVirtualThreadPerTaskExecutor()) {
    for (var call : pendingToolCalls) {
        executor.submit(() -> {
            ApprovalResult r = manager.waitForApproval(call.id, call.tool, call.args);
            // ... 继续执行或拒绝
        });
    }
}
```

跟 Go 的最大区别：Java 21 虚拟线程**在阻塞时把底层 OS 线程让给其他虚拟线程**（ForkJoinPool 调度），行为近似 goroutine 的 M:N 调度。但 Java 没有 `select` 关键字，多 Channel 等待需要 `CompletableFuture.anyOf()` 模拟。

### 选型建议

| 场景 | 推荐方案 |
|------|---------|
| CLI / 单 Agent | Python `Event` / Java `BlockingQueue`，最简单 |
| 高并发多 ToolCall 审批 | Go goroutine / Java 21 虚拟线程 |
| 复杂编排（异常传播 / 链式回调）| Java `CompletableFuture` |
| 已有 asyncio 协程的项目 | Python `asyncio.Event` + 整 Engine 重构为 `async/await` |
| 飞书 Webhook + 简单 CLI | Python `Event`（py-tiny-claw 现状）|

**py-tiny-claw 的取舍**：保留同步线程设计，原因是当前 Engine 是同步 ReAct Loop，重构为 asyncio 是大手术。串行阻塞在单 Agent 场景下完全够用，且代码简单可靠。如果未来需要"主 Agent 并发审批 + 多 Subagent"，那是个独立的重构工作（参考演进方向第 2 条）。

## 局限性与演进方向

- **黑名单已可配置**。当前 `PermissionsConfig` 默认规则写死在 `DEFAULT_RULES` 里，但支持通过 `<work_dir>/.claw/permissions.yaml` 完全覆盖 + mtime 热加载，参考 [docs/21-permissions-yaml.md](21-permissions-yaml.md)。
- **ask 时不挂起整个 Engine**。当前 Middleware 在 `Registry.execute` 同步线程里同步阻塞——意味着 Engine 同一时刻只能等一个审批。如果未来需要并发多个 ToolCall 各自等各自的审批，要改成"每 ToolCall 独立协程 + Channel"。当前 ReAct Loop 是串行结构，这个并发问题不影响单 Agent 场景。
- **CLI 审批要走 stdin**。这意味着 Agent 跑在非交互式管道时（stdin 被重定向）会卡住。CLI 模式已经提供 `--no-approval` 关闭开关；CI / 脚本场景应默认关掉。`StdinHumanChannel` 内部已经用 `daemon=True` 后台线程，stdin 关闭时自动退出，不影响 Engine 主体。
- **HumanChannel 与 chatID 的映射**。当前 `StdinHumanChannel` 是单用户；飞书场景下要"哪个群批准的任务只能被同群批准"，需要在 `HumanChannel` 增加 `chat_id` 维度，由 `FeishuHumanChannel` 实现（`approval.py` 那边不用改——它只关心 taskID，不关心 chatID）。
- **拒绝时的反馈粒度**。当前 deny 直接报"执行被系统拦截：..."，模型只能"换个命令试试"。可以扩展成"deny 并附带推荐替代命令"（如 `rm -rf` 提示用 `trash` 或先 `mv` 到回收站），让模型能更聪明地自救。这一层可以在 Middleware 内部加 `RecoveryHintMiddleware` —— 它针对 deny 返回，附加替代建议。
- **Middleware 扩展点**。当前只内置"危险命令拦截"一个 Middleware。未来可以扩展：
  - `PiiDetectionMiddleware`：检测 args 里是否有 PII（手机号 / 身份证 / 信用卡）
  - `RedactionMiddleware`：自动把 PII 替换成占位符（再交给模型）
  - `RateLimitMiddleware`：限制某工具单位时间调用次数
  - `QuotaMiddleware`：限制某 Session 累计 token / ToolCall 数量
  - `AuditMiddleware`：把所有 ToolCall 落库做合规审计
  这些都只需要写一个新的 `MiddlewareFunc` 挂到链上，参考 [human_in_the_loop/defaults.py](../../src/tiny_claw/human_in_the_loop/defaults.py) 的 `build_default_chain()`。
  
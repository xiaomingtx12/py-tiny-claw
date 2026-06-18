# 17｜Plan Mode：状态外部化与长程任务断点续传

## 问题

Context Compaction 解决了 API 单次请求的 Token 溢出问题，但它自身带来一个新副作用：**远期历史会被永久掩码或截断**。这意味着：

- Agent 跑过几十轮后，已经忘记自己最初的全局架构规划
- Agent 不知道还有哪些子模块没处理
- 最致命的是：进程一旦重启，`Session` 内存清零，几天的工作量全部丢失

传统 AI 框架的应对方式是在引擎内部维护复杂的状态机、图数据库或向量数据库。这种做法带来三个问题：

- 维护成本极高
- 状态藏在黑盒里，人类无法直接查看、调试、干预
- 进程崩溃时容易丢数据

## 解决方案

采用**状态外部化（Externalized State）**哲学：让 Agent 把"大脑状态"直接写进工作区的 Markdown 文件。

在 `py-tiny-claw` 中，工作区被隔离在 `work_dir` 之内，Agent 拥有 `read_file` / `write_file` / `edit_file` 三个原子 I/O 工具，天然具备读写文件的能力。我们引导它用两个约定俗成的文件记录状态：

- `PLAN.md`：宏大架构设计、重构思路、全局约束
- `TODO.md`：细颗粒度 Checklist + 当前进度

这种设计的优势：

1. **绝对可观测**：随时在编辑器中打开 `TODO.md`，看到 Agent 现在在干嘛、接下来要干嘛
2. **零成本人机协同（Human-in-the-loop）**：Agent 走偏时，直接手动改 `TODO.md` 即可纠偏，下一个 Turn 自动接受人类的修订
3. **天然跨会话与断电持久化**：进程崩溃 100 次，`TODO.md` 还在就还能恢复
4. **极致节省 Context Window**：把长程规划沉淀在物理文件中，Agent 只需在迷茫时 `read_file` 一次即可唤醒记忆

### 引入 Plan Mode 开关

如果对所有任务都强制写 `PLAN.md` / `TODO.md`，Agent 会变成"注重繁文缛节的官僚"——用户问"用 bash 跑一下 `go version`"，它也会先创建 `PLAN.md` 写上"我的计划是运行 go version"。

业界实践（Claude Code 等）的方案是：**Plan Mode 是可选架构开关**。简单任务关掉，复杂长程任务显式开启。

## Python 模块映射

```
src/tiny_claw/
├── context/
│   ├── composer.py        # 【修改】接受 plan_mode 开关，开启时追加 PLAN/TODO 规则
│   └── ...
├── engine/
│   └── loop.py            # 【修改】AgentEngine 暴露 plan_mode 配置项
└── cli.py                 # 【修改】新增 --plan-mode / --no-plan-mode 参数
```

## 关键设计决策

### 1. 通过 Prompt 注入实现，不写引擎逻辑

`Plan Mode` 不需要在 `engine/loop.py` 中加任何专门处理记忆的代码。它的全部行为契约都通过**动态注入到 System Prompt**实现：

- 关闭：System Prompt 与之前完全相同
- 开启：在第 1 层（极简内核）之后追加"长程任务与状态外部化强制规范"段

Agent 读到这个段落后，行为上就变成"必须先嗅探环境、单步执行、迷失时自救"。这是通过 prompt 微代码（micro-code）实现行为引导。

### 2. 三段强制协议

Plan Mode 开启时，注入到 System Prompt 的规则是三段"绝对顺序"：

```text
[STEP 1: 强制环境嗅探]
  - 用 bash 检查工作区根目录是否存在 PLAN.md / TODO.md
  - 分支 A（全新任务）：不存在 → 立即 write_file 创建两个文件
  - 分支 B（断点续传）：已存在 → 绝对不要覆盖！直接 read_file 寻找第一个未勾的 [ ] 继续

[STEP 2: 严格单步执行与实时打勾]
  - 每完成一个子任务后必须立即 edit_file 把 [ ] 改成 [x]
  - 绝对不允许"一口气写完所有代码最后再打勾"

[STEP 3: 迷失时的自救]
  - 遇到报错或迷茫时，立即 read_file 重新读取 TODO.md 确认位置
```

### 3. Engine 暴露 `plan_mode` 配置项

`AgentEngine.__init__` 增加 `plan_mode: bool = False` 参数。Engine 不直接读这个值，而是每次 `run_once` 构造 `PromptComposer(work_dir, plan_mode)`，由 composer 决定如何拼装 System Prompt。

### 4. CLI 开关

CLI 增加 `--plan-mode` / `--no-plan-mode`（默认 False，即关闭）。简单问答场景不开启；用户主动说"按计划执行"或显式传 `--plan-mode` 时才打开。

## 关键接口

```python
# src/tiny_claw/context/composer.py
class PromptComposer:
    def __init__(
        self,
        work_dir: Path,
        plan_mode: bool = False,  # 新增
    ) -> None: ...

    def build(self) -> Message: ...
    #   - plan_mode=False: 输出与之前完全相同（极简内核 + CLAW.md + Skills）
    #   - plan_mode=True:  在内核与 CLAW.md 之间追加"PLAN/TODO 强制规范"段

# src/tiny_claw/engine/loop.py
class AgentEngine:
    def __init__(
        self,
        provider: LLMProvider,
        registry: ToolRegistry,
        enable_thinking: bool = True,
        compactor: Compactor | None = None,
        plan_mode: bool = False,  # 新增
    ) -> None: ...
```

## 实现步骤

1. 修改 `src/tiny_claw/context/composer.py`：
   - `__init__` 增加 `plan_mode: bool = False` 参数
   - 在 `build()` 中，如果 `plan_mode` 为 True，在极简内核之后、CLAW.md 之前注入"长程任务与状态外部化强制规范"段
2. 修改 `src/tiny_claw/engine/loop.py`：
   - `AgentEngine.__init__` 增加 `plan_mode: bool = False` 参数
   - `run_once` 中构造 `PromptComposer(session.work_dir, plan_mode=self.plan_mode)`
3. 修改 `src/tiny_claw/cli.py`：
   - argparse 增加 `--plan-mode` / `--no-plan-mode`（store_true / store_false，默认 False）
   - 转发到 `AgentEngine(..., plan_mode=args.plan_mode)`
4. 更新 `AGENTS.md` 的"已实现章节"列表

## 验证方式

### 1. 单元测试（MockProvider，必跑）

在 `tests/test_plan_mode.py` 中覆盖：

| 测试 | 验证内容 |
|------|---------|
| `test_composer_plan_mode_off_no_rules` | plan_mode=False 时，System Prompt 不含"PLAN.md" / "TODO.md" 字样 |
| `test_composer_plan_mode_on_injects_rules` | plan_mode=True 时，System Prompt 包含"长程任务" / "状态外部化" / "PLAN.md" / "TODO.md" / "STEP 1" / "STEP 2" / "STEP 3" 全部关键标签 |
| `test_composer_plan_mode_preserves_core_and_claw` | plan_mode=True 时，极简内核和 CLAW.md 仍然存在，规则插在中间 |
| `test_engine_default_plan_mode_off` | 不传 plan_mode 时，Engine 内部 composer 走 plan_mode=False 分支 |
| `test_engine_plan_mode_on_propagates_to_composer` | plan_mode=True 时，Engine 构造的 composer 实例的 plan_mode 属性为 True |
| `test_cli_plan_mode_flag` | CLI 解析 `--plan-mode` / `--no-plan-mode` 后正确传递到 Engine |

## 与 Thinking 阶段 `planned_tool_calls` 的关系

Plan Mode 和 [docs/05-thinking.md](05-thinking.md) 里的 Thinking 阶段 `planned_tool_calls`
是**互补而非冲突**的两种规划机制：

| 维度 | Plan Mode | thinking `planned_tool_calls` |
|---|---|---|
| 作用时间 | 任务开始（一次性注入 prompt）| 每轮 ReAct 循环 |
| 粒度 | 任务级（哪些 Checkbox）| 步骤级（这一轮调哪个工具）|
| 存储介质 | 文件系统（PLAN.md / TODO.md）| Message schema 字段（瞬时）|
| 持久化 | ✅ 跨进程、人类可编辑 | ❌ 仅 Session 内存 |
| 触发 | `--plan-mode` 显式开关 | enable_thinking=True 时自动 |
| Engine 互感知 | 不感知（通过 composer 注入 prompt）| 不感知（通过 Message 字段）|

**嵌套关系**：

```text
任务开始（Plan Mode 开启）
  ↓ PLAN.md 写宏观架构，TODO.md 列 Checkbox
  ↓
  Turn 1:
    Thinking 阶段 → planned_tool_calls=[list_dir]   # 这一轮的步骤级规划
    Action 阶段 → 实际调 list_dir
    tool_result → 写 TODO.md - [x] 步骤 1           # Plan Mode 收尾
  Turn 2:
    Thinking 阶段 → planned_tool_calls=[read_file]  # 下一轮
    ...
```

两者**职责清晰互不干扰**：
- Plan Mode 决定"任务要分几步、每步叫什么名字"
- planned_tool_calls 决定"这一步要调哪个工具、参数是什么"

**未来可能的协同点**：在 thinking 阶段注入的 plan hint 里附 TODO.md 进度摘要，让
thinking 阶段模型知道"全局当前在哪一步"——但这是 hint 增强，不改变两者独立抽象。

### 2. 真实模型测试（可选）

```bash
# 第一次启动：创建 PLAN.md / TODO.md
python main.py --plan-mode --prompt "搭建一个极简的 HTTP 服务" --dir /tmp/plan-test

# 第二次启动：模拟进程重启，验证断点续传
python main.py --plan-mode --prompt "继续完成之前的任务" --dir /tmp/plan-test
```

真实调用需要 API Key；不强制每次都跑。验证点是第二次启动后，Agent 通过 `read_file` 读取 `TODO.md`、找到未勾的 `[ ]`、从断点继续，而不是覆盖 `PLAN.md`。

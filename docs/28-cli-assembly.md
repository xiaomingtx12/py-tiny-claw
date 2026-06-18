# 28｜CLI Assembly：拼装完整引擎，端到端实战

## 问题

前面 17-27 的模块都是散装零件：Main Loop、Tools、Compactor、CostTracker、Tracing、Subagent。它们各自经过单元测试，但没有组装成一个随时可编译、可运行的完整 CLI 工具。

用户不能每次都写 Python 脚本来驱动 Agent。需要一个像 `git` 或 `docker` 一样易用的命令行入口。

## 解决方案

将所有模块按依赖关系组装到 `cli.py` 中，提供三种运行模式（CLI / 飞书 Webhook / 飞书 WebSocket）。

### 依赖注入图

```
cli.main()
  ├── 解析命令行参数
  ├── 加载 .env 环境变量
  └── _build_engine(args, work_dir, session_id)
        │
        ├── Session (账单累加)
        ├── read_only_registry (ListDir + ReadFile + Bash) → 给 Subagent 用
        ├── main_registry (ListDir + ReadFile + WriteFile + Bash + EditFile + ReadSkill)
        │     └── set_middleware_chain() (危险命令拦截)
        ├── real_provider → CostTracker 包裹 → tracked_provider
        ├── AgentEngine(tracked_provider, main_registry, ...)
        └── SubagentTool(engine, read_only_registry) → 注册到 main_registry
```

**关键顺序依赖**：SubagentTool 需要 Engine 引用（作为 AgentRunner），所以必须先创建 Engine 再注册 SubagentTool。

## Python 模块映射

```
src/tiny_claw/
├── cli.py                   # 完整组装逻辑
│   ├── build_parser()       # 命令行参数定义
│   ├── _build_engine()      # 核心组装函数（三种模式共享）
│   ├── _main_cli()          # CLI 模式入口
│   ├── _main_feishu()       # 飞书 Webhook 模式入口
│   └── _main_feishu_ws()    # 飞书 WebSocket 模式入口
├── config/
│   └── env.py               # .env 文件加载
├── context/
│   ├── composer.py          # PromptComposer（组装 System Prompt）
│   ├── compactor.py         # Compactor（上下文压缩）
│   ├── recovery.py          # RecoveryManager（错误救援）
│   └── skill.py             # SkillLoader（技能加载）
├── engine/
│   ├── loop.py              # AgentEngine（Main Loop + run_sub）
│   └── reminder.py          # ReminderInjector（死循环检测）
├── observability/
│   ├── tracker.py           # CostTracker（成本追踪）
│   └── trace.py             # Tracing（链路追踪）
├── provider/
│   ├── mock.py              # MockProvider
│   ├── anthropic_provider.py # Claude
│   ├── openai_compatible.py  # DeepSeek / Qwen / 智谱 / MiniMax
│   └── config.py             # Provider 配置
├── session/
│   └── session.py           # Session + SessionManager
├── tools/
│   ├── registry.py          # ToolRegistry
│   ├── subagent.py          # SubagentTool
│   ├── bash.py              # BashTool
│   ├── read_file.py         # ReadFileTool
│   ├── write_file.py        # WriteFileTool
│   ├── edit_file.py         # EditFileTool
│   ├── list_dir.py          # ListDirTool
│   └── read_skill.py        # ReadSkillTool
├── thinking/
│   ├── stage.py             # ThinkingStage
│   └── dsml.py              # DSML 解析
├── human_in_the_loop/
│   ├── middleware.py         # MiddlewareChain
│   ├── approval.py          # ApprovalManager
│   ├── permissions.py       # PermissionsConfig
│   └── human_channel.py     # HumanChannel 抽象
└── reporter/
    ├── terminal.py           # TerminalReporter
    ├── feishu_bot.py         # FeishuBot
    └── feishu_reporter.py    # StreamingFeishuReporter
```

## CLI 参数

| 参数 | 默认值 | 说明 |
|------|--------|------|
| `--prompt` | "列出文件" | 交给 Agent 的任务描述 |
| `--dir` | `.` | 工作区目录路径 |
| `--plan-mode` / `--no-plan-mode` | off | 开启 Plan Mode（注入 PLAN.md / TODO.md 规范） |
| `--provider` | mock | 模型选择：mock / anthropic / openai-compatible / qwen / miniamx / deepseek |
| `--model` | — | 覆盖 Provider 默认模型名 |
| `--no-thinking` | off | 关闭每轮行动前的慢思考阶段 |
| `--mode` | cli | 运行模式：cli / feishu / feishu-ws |
| `--port` | 48080 | 飞书 Webhook 模式的 HTTP 端口 |
| `--approval` / `--no-approval` | on | 开启/关闭危险命令拦截与人工审批 |

## 核心组装代码

```python
# cli.py 的 _build_engine()
def _build_engine(args, work_dir, session_id):
    session = Session(session_id=session_id, work_dir=work_dir)

    # 1. 只读注册表（给 Subagent 用，日志静默）
    read_only_registry = ToolRegistry()
    read_only_registry.register(ListDirTool(work_dir))
    read_only_registry.register(ReadFileTool(work_dir))
    read_only_registry.register(BashTool(work_dir))

    # 2. 主注册表
    registry = ToolRegistry()
    registry.register(ListDirTool(work_dir))
    registry.register(ReadFileTool(work_dir))
    registry.register(WriteFileTool(work_dir))
    registry.register(BashTool(work_dir))
    registry.register(EditFileTool(work_dir))
    registry.register(ReadSkillTool(PromptComposer(work_dir).skill_loader))
    registry.set_middleware_chain(_build_middleware_chain(args.approval))

    # 3. Provider → CostTracker 包裹
    real_provider = create_provider(args.provider, args.model)
    tracked_provider = CostTracker(real_provider, model_name=args.model, session=session)

    # 4. Engine
    engine = AgentEngine(provider=tracked_provider, registry=registry,
                         enable_thinking=not args.no_thinking, plan_mode=args.plan_mode)

    # 5. Subagent（必须在 Engine 创建之后）
    registry.register(SubagentTool(engine, read_only_registry))

    return engine, registry, session
```

三种运行模式（CLI / 飞书 Webhook / 飞书 WebSocket）共享 `_build_engine()`，只是入口和通信层不同。

## 验证方式

### MockProvider 测试（无需 API Key）

```bash
# 最简单的测试
python -m tiny_claw --prompt "列出当前目录的文件"

# 测试 Plan Mode
python -m tiny_claw --plan-mode --prompt "创建 hello.py 文件，内容是 print('hello')"

# 测试审批拦截
python -m tiny_claw --approval --prompt "执行 bash 命令 rm -rf /tmp/test"
# → Middleware 拦截，终端提示审批
```

### 真实模型测试

```bash
# DeepSeek（便宜）
python -m tiny_claw --provider deepseek --prompt "用 bash 执行 date 命令查看时间"

# Claude（强推理）
python -m tiny_claw --provider anthropic --model claude-sonnet-4-20250514 \
  --prompt "读取当前目录的所有 Python 文件，统计总行数"

# 完整实战：让 Agent 自主探索并修复 Bug
mkdir -p workspace
cat > workspace/main.go << 'EOF'
package main
import ("fmt"; "sync")
func main() {
    var count int
    var wg sync.WaitGroup
    for i := 0; i < 1000; i++ {
        wg.Add(1)
        go func() { defer wg.Done(); count++ }()
    }
    wg.Wait()
    fmt.Printf("Count: %d\n", count)
}
EOF

python -m tiny_claw --provider deepseek --plan-mode --dir ./workspace \
  --prompt "这个项目有并发安全问题，请找到问题文件、分析原因并修复"
```

### 飞书模式测试

```bash
# 设置环境变量
export FEISHU_APP_ID=cli_xxx
export FEISHU_APP_SECRET=xxx
export DEEPSEEK_API_KEY=xxx

# WebSocket 长连接模式（无需公网 IP）
python -m tiny_claw --mode feishu-ws --provider deepseek --dir ./workspace

# Webhook 模式（需要 ngrok 或公网 IP）
python -m tiny_claw --mode feishu --port 48080 --provider deepseek --dir ./workspace
```

## 设计决策

**Q: 为什么用 `_build_engine()` 而不是每个模式各写一套？**

三种模式（CLI / 飞书 Webhook / 飞书 WebSocket）的引擎组装逻辑完全相同，只有通信层不同。抽取公共函数消除 ~100 行重复代码。

**Q: 为什么 SubagentTool 必须在 Engine 创建之后注册？**

SubagentTool 的构造函数需要 `AgentRunner` 实例（即 Engine）。如果先注册 SubagentTool 再创建 Engine，就会形成鸡生蛋的循环依赖。

**Q: 为什么 read_only_registry 的注册日志被静默了？**

read_only_registry 是 Subagent 的内部实现细节，它的注册日志对用户没有信息价值，反而会造成"为什么工具注册了两次"的困惑。通过临时提升日志级别来静默。

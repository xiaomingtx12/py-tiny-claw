# 30｜TUI 终端交互界面

## 问题描述

py-tiny-claw 目前只支持两种交互形态：

1. **CLI 单次执行**（`claw --prompt "..."`）：跑完即退出，无法连续多轮对话，无法中途调整参数。
2. **飞书 Bot**：需要公网/Token 配置，本地开发体验割裂。

开发者本人在终端调试 agent 时，最痛的三个问题：

- 看不到"为什么 agent 这样想"——只有结果，没有 trace
- 看成本要等跑完查日志，无法实时
- 切换 provider/model 要重启进程、重新敲命令

## 解决方案

新增 **TUI（Terminal User Interface）模式**：用 Textual 实现的本地终端界面，启动后保持常驻，支持连续对话、实时 trace、可视化状态、运行时切换配置。

### 目标

- 一个命令进入 TUI：`claw --tui`（或无参数默认进入）
- 三栏布局：对话流 / Trace 树 / 状态栏
- 实时显示每轮的 step、cost、token
- Tab 打开 Settings，可改 workspace / provider / model / stream，**变更立即生效**
- 不破坏现有 CLI 模式（保留向后兼容）

### 非目标

- 不做 Web UI（Streamlit 等）
- 不做远程协作 / 多用户
- 不重写 agent loop / reporter 抽象
- 不替代飞书 Bot（飞书模式仍独立运行）

---

## 架构：解耦点选择

**关键决策：TUI 不侵入 agent loop，而是实现 `Reporter` 协议。**

```
┌─────────────────────────────────────────────────────────────┐
│                     Textual App (main thread)                │
│  ┌──────────┐  ┌──────────────┐  ┌─────────────────────┐    │
│  │  Header  │  │  Chat widget │  │  Trace widget       │    │
│  │  状态条  │  │  (Rich Log)  │  │  (Textual Tree)     │    │
│  └──────────┘  └──────────────┘  └─────────────────────┘    │
│        ↑              ↑                  ↑                  │
│        └──────────────┴──────────────────┘                  │
│                │ post_message │                               │
│                ↓                                             │
│  ┌──────────────────────────────────────────────────────┐   │
│  │  TUIReporter : Reporter  (single source of truth)    │   │
│  │  - on_thinking → 推 "思考中" 到 chat                 │   │
│  │  - on_tool_call → 推 tool call 到 chat + trace       │   │
│  │  - on_tool_result → 推 result 到 chat                │   │
│  │  - on_message → 推 assistant message 到 chat         │   │
│  └──────────────────────────────────────────────────────┘   │
│                ↑                                             │
└────────────────┼─────────────────────────────────────────────┘
                 │
┌────────────────┼─────────────────────────────────────────────┐
│  AgentEngine  │  (worker thread)                            │
│  - run_once() 在后台线程跑，TUIReporter 跨线程 post_message  │
└─────────────────────────────────────────────────────────────┘
```

**为什么这样切**：

1. **零侵入**：`Reporter` 协议已经存在并被 Engine 调用，TUI 只是一个新实现。
2. **可重放**：`TerminalReporter` / `TUIReporter` / `FeishuReporter` 是同级的，可以共存（比如调试时同时打开飞书和 TUI）。
3. **测试简单**：TUIReposter 接收事件、调用 `app.post_message()`，可以直接单测。

---

## 键位设计

| 键 | 行为 |
|---|---|
| `Enter` | 发送当前输入 |
| `↑` / `↓` | 历史命令切换 |
| `Tab` | 打开/关闭 Settings Screen |
| `p` | 切换 Provider（弹出 quick select） |
| `m` | 切换 Model |
| `d` | 切换 Workspace |
| `Ctrl+L` | 清屏（仅 chat 区域） |
| `Ctrl+C` | 退出 TUI |
| `Ctrl+S` | 手动保存当前 session 到磁盘 |

**底部状态栏常驻显示**（不需要打开设置就能看到）：
```
step 3 │ cost ¥0.024 │ 12.4k tok │ Enter send │ Tab settings │ Ctrl+C quit
```

---

## 布局

```
┌─ tiny-claw ──────────────────────────────────────────────────┐
│ ⚙ [Tab: Settings]  📂 ./  🤖 anthropic / claude-sonnet-4-6   │
├──────────────────────────┬──────────────────────────────────┤
│ Chat                     │ Trace                              │
│ ┌─ user ─────────────┐   │ ▾ Agent.Run                       │
│ │ 读取 README.md      │   │   ▾ Turn-1                       │
│ └─────────────────────┘   │     • LLM.Thinking   230ms       │
│ ┌─ thinking ─────────┐   │     • LLM.Action      1.2s       │
│ │ 思考中...           │   │     ▾ read_file      12ms        │
│ └─────────────────────┘   │       → README.md                │
│ ┌─ assistant ────────┐   │   ▾ Turn-2                       │
│ │ 我已经读取...       │   │     • LLM.Action      0.8s       │
│ └─────────────────────┘   │     • LLM.Action      0.9s       │
│ ┌─ tool: read_file ─┐   │   ...                             │
│ │ ✓ README.md (1KB)  │   │                                   │
│ └─────────────────────┘   │                                   │
├──────────────────────────┴──────────────────────────────────┤
│ > _                                                           │
├───────────────────────────────────────────────────────────────┤
│ step 3 │ cost ¥0.024 │ 12.4k tok │ anthropic │ ⏎ send │ ⏏ quit│
└───────────────────────────────────────────────────────────────┘
```

### 区域职责

- **Header**（高 1 行）：当前 workspace / provider / model，Tab 提示
- **Chat**（左半屏）：Rich Log 滚动消息流
  - user / assistant / thinking / tool_call / tool_result 五种角色配色
  - 超过 200 字符的工具输出截断显示（点 `Enter` 看完整）
- **Trace**（右半屏）：Textual Tree widget 显示当前 session 的 Span Tree
  - 每个 span 显示耗时
  - 自动滚动到当前 span
- **Input**（高 3 行）：多行输入框（Shift+Enter 换行）
- **Status**（高 1 行）：实时 step / cost / tokens + 键位提示

---

## 模块拆分

```
src/tiny_claw/tui/
  ├── __init__.py
  ├── app.py              # Textual App 入口（TinyClawApp）
  ├── reporter.py         # TUIReporter：Reporter 协议实现，post_message 推事件
  ├── runner.py           # TuiRunner：在线程里跑 engine.run_once，把结果灌给 App
  ├── settings.py         # SettingsStore：workspace/provider/model 状态 + 持久化
  ├── widgets/
  │   ├── __init__.py
  │   ├── chat.py         # ChatLog（RichLog 子类）
  │   ├── trace.py        # TraceTree（Tree 子类，订阅 trace 当前 span）
  │   ├── status.py       # StatusBar
  │   └── input.py        # PromptInput
  └── screens/
      ├── __init__.py
      └── settings.py     # SettingsScreen（ModalScreen）
```

### 模块职责单一性

| 模块 | 职责 | 不做什么 |
|---|---|---|
| `TuiRunner` | 在线程里跑 agent 循环 | 不做 UI 渲染 |
| `TUIReporter` | 把 engine 事件转为 Textual Message | 不管事件发送给谁、不做持久化 |
| `SettingsStore` | 状态读写、.env 探测、JSON 持久化 | 不做 UI、不感知 App |
| `widgets/chat.py` | 渲染消息流 | 不接收用户输入 |
| `widgets/trace.py` | 渲染 Span Tree | 不调 trace API（只接收已构造好的 span） |
| `app.py` | 装配 widgets、绑定事件、生命周期管理 | 不做具体渲染逻辑、不存业务状态 |

---

## 关键流程

### 1. 启动流程

```
$ claw --tui

cli.main()
  └─ args.tui == True
     └─ TUIApp.from_args(args).run()
        ├─ load SettingsStore (from ~/.tiny-claw/tui-state.json)
        ├─ detect .env (work_dir 上溯)，注入 API Key 到 os.environ
        ├─ build engine / registry / session (复用 _build_engine)
        ├─ 装配 TUIReporter + TuiRunner
        └─ Textual App.run() 进入事件循环
```

### 2. 用户发送一条消息

```
PromptInput.Submitted("读取 README.md")
  └─ app.on_prompt_submitted(event)
     ├─ chat.write_user_prompt(event.value)
     ├─ runner.run_once_async(event.value)
     │   └─ worker thread: engine.run_once(session)
     │       └─ TUIReporter.on_tool_call/on_tool_result/on_message
     │           └─ app.post_message(MessageEvent(...))  # 跨线程
     │               └─ 主线程: on_message_event → chat.append / trace.refresh
     └─ input.clear()
```

### 3. 切换 Provider

```
SettingsScreen.Apply(provider="anthropic", model="claude-opus-4-6")
  └─ app.apply_settings(new)
     ├─ SettingsStore.save(new)
     ├─ 重建 tracked_provider + engine（保留 session 上下文）
     ├─ TUIReporter 重新注入新 engine
     └─ status.refresh()
```

---

## 状态持久化

存 `~/.tiny-claw/tui-state.json`（Textual App 退出时自动写）：

```json
{
  "workspace": ".",
  "provider": "anthropic",
  "model": "claude-sonnet-4-6",
  "max_steps": 30,
  "stream": true,
  "last_prompts": ["读取 README.md", "列出文件"]
}
```

**不存 API Key**：始终从 `.env` 文件读取，启动时探测 work_dir 上溯链。

---

## 测试策略

| 测试对象 | 方法 |
|---|---|
| `TUIReporter` | 单元测试：用 fake app 验证 `post_message` 被正确调用 |
| `SettingsStore` | 单元测试：tmp_path 下读写 JSON，验证 schema |
| `TuiRunner` | 单元测试：用 mock engine 验证线程 + 异常传播 |
| App 整体 | 不做单测（Textual App 测试成本高），靠手动 smoke + docs demo |
| 回归 | `pytest tests/` 不破坏现有测试 |

---

## 实施步骤

1. **骨架**（独立 commit）：建 `tui/` 包 + 空 App + cli.py 入口接入 + `pyproject.toml` optional 依赖
2. **Widgets**（独立 commit）：实现 4 个 widgets，App 把它们拼起来能跑
3. **Reporter + Runner**（独立 commit）：TUIReporter + TuiRunner 实现，能跑 MockProvider 对话
4. **Settings**（独立 commit）：SettingsScreen + SettingsStore 持久化 + 即时切换
5. **打磨 + 文档**（独立 commit）：键位提示、配色、docs/30-tui.md、demo gif（可选）

预计代码量：~600 行 + 文档 200 行。

---

## 主要权衡

- **TUI vs Web**：选择 TUI 是因为开发者本人是核心用户，终端环境原生契合。
- **重写 App vs 增量**：每个 widgets 独立可测，先骨架再填充，避免一次性大 PR 难 review。
- **API Key 持久化**：不存 TUI state 而走 `.env`，避免明文散落多份。
- **不实现 Stream 模式**：流式 Provider 接口已存在（AnthropicProvider），但 TUI 消息流按"完成一整块追加"渲染已足够清晰，避免 UI 闪烁。
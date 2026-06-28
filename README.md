# py-tiny-claw

本项目是根据「从 0 开始构建 Agent Harness」教程逐章实现的 Python 版 Agent Harness。

不使用重型 Agent 框架，用极简 Main Loop 驱动 ReAct 推理：`engine` 只维护上下文时间线，不耦合具体模型 SDK 或工具实现；`provider` 负责把内部 schema 翻译为外部模型 API；`tools` 负责真实世界动作，且必须限制在工作区边界内。

当前已经具备：

- 透明的 ReAct 风格主循环（Two-Stage ReAct：Thinking 慢思考 + Action）
- LLM Provider 抽象接口（Anthropic / OpenAI 兼容 / 千问 / minimax / DeepSeek / Mock）
- Tool Registry 工具注册与并发分发机制
- 工作区边界内的工具集：`read_file` / `write_file` / `edit_file` / `list_dir` / `bash` / `read_skill` / `subagent`
- 人机协同层：Middleware 高危命令拦截 + 飞书/CLI 人工审批 + 可配置权限规则（`.claw/permissions.yaml`）
- 上下文工程：System Prompt 组装、Context Compaction 阶梯降级、Error Recovery、System Reminders、Skill 渐进式加载
- Plan Mode：状态外部化（PLAN.md / TODO.md 断点续传）
- 可观测性：Reporter 事件流、Tracing、Cost Tracker、TUI 实时 Trace 树

想了解"为什么这样设计"，请看 [docs/](docs/) 下的设计与实现文档。

## 快速启动

默认启动，不需要 API Key（默认使用 `MockProvider`）：

```bash
python main.py
```

不传参数时默认执行 `列出文件`。读取文件示例：

```bash
python main.py --prompt "读取 README.md" --dir .
```

也可以使用标准包启动方式：

```bash
PYTHONPATH=src python -m tiny_claw --prompt "列出文件" --dir .
```

### TUI 模式（终端交互界面）

```bash
PYTHONPATH=src python -m tiny_claw --tui
# 或
PYTHONPATH=src python -m tiny_claw --tui --dir .
```

TUI 模式提供连续对话、实时 Trace 树、即时切换 Provider/Model 等能力，
详见 [docs/30-tui.md](docs/30-tui.md)。首次使用需要 `pip install -e ".[tui]"`。

键位：`Tab` 打开设置 / `p` 切 Provider / `m` 切 Model / `Ctrl+L` 清屏 / `Ctrl+C` 退出。

安装后可以使用命令行入口：

```bash
pip install -e .
claw --prompt "列出文件" --dir .
```

## 运行测试

只跑相关测试（推荐，反馈最快）：

```bash
PYTHONPATH=src python -m pytest tests/test_context_compactor.py -v
```

完整套件（仅在 CI / 提 PR / 收尾验证时跑）：

```bash
PYTHONPATH=src python -m pytest
```

默认使用 `MockProvider`，不依赖真实 API Key 与额度。

## 真实 Provider

项目会自动读取根目录 `.env`。可以先复制示例文件：

```bash
cp .env.example .env
```

`.env` 已被 `.gitignore` 忽略，请不要提交真实 API Key。

依赖按需安装：

```bash
pip install -e ".[anthropic]"        # Anthropic
pip install -e ".[openai-compatible]" # OpenAI 兼容 / 智谱 / 千问 / minimax / DeepSeek
pip install -e ".[llm]"              # 全部 LLM 可选依赖
pip install -e ".[feishu]"           # 飞书集成
pip install -e ".[tui]"              # TUI 终端界面
```

支持的 Provider（`--provider` 参数）：

| Provider | 说明 | 默认模型（以 `provider/config.py` 为准）|
|----------|------|----------------------------------------|
| `mock` | 默认，不依赖 API Key | — |
| `anthropic` | 官方 Anthropic SDK | `claude-opus-4-8` |
| `openai-compatible` | OpenAI 兼容协议（智谱等）| `glm-4.7` |
| `qwen` | 通义千问，复用 OpenAI 兼容 | `qwen-plus` |
| `minimax` | minimax 大模型，复用 OpenAI 兼容 | `MiniMax-M2.7` |
| `deepseek` | DeepSeek，复用 OpenAI 兼容 | `deepseek-chat` |

Anthropic 示例：

```bash
set ANTHROPIC_API_KEY=你的_API_KEY
python main.py --provider anthropic --prompt "列出文件"
```

智谱示例（OpenAI 兼容）：

```bash
set ZHIPU_API_KEY=你的_API_KEY
python main.py --provider openai-compatible --prompt "列出文件"
```

千问示例：

```bash
# .env 中配置 QWEN_API_KEY 后
python main.py --provider qwen --prompt "列出文件"
python main.py --provider qwen --model qwen-max --prompt "读取 README.md"
```

## 项目结构

```text
src/tiny_claw/
├── cli.py                  # CLI 入口组装层
├── config/                 # 环境变量加载等本地配置
├── engine/                 # 核心引擎层（AgentEngine / Main Loop + Reminder）
├── schema/                 # 公共数据结构层（Message / Role / ToolCall / ToolResult / ToolDefinition）
├── provider/               # LLM Provider 抽象与实现（含 config.py）
├── thinking/               # Two-Stage ReAct 的 Thinking 阶段
├── tools/                  # 工具与执行层（registry + read_file/write_file/edit_file/bash/list_dir/read_skill/subagent）
├── context/                # 上下文工程（composer / skill / compactor / recovery）
├── human_in_the_loop/      # 人机协同（Middleware / Approval / Permissions / HumanChannel）
├── session/                # 会话历史与物理隔离
├── reporter/               # 单向事件流
├── observability/          # Tracing / Cost Tracker
├── eval/                   # Benchmark 评估
└── tui/                    # 终端交互界面
```

## 文档

设计与实现文档位于 [docs/](docs/)，按章节编号组织；关键设计决策见 [docs/design/](docs/design/)，历史 bug 记录见 [docs/bugs/](docs/bugs/)。
全量文档索引见 [docs/README.md](docs/README.md)。

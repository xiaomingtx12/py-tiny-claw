# AGENTS.md

本文件是给 Agent 阅读的项目开发指南。进入本项目后，优先遵守这里的约定。

## 项目目标

`py-tiny-claw` 是参考 从0开始构建Agent Harness 教程逐章实现的 Python 版 Agent Harness。

核心思想：

- 不使用厚重 Agent Framework。
- 用极简 Main Loop 驱动 ReAct / Two-Stage ReAct。
- `engine` 只维护上下文时间线，不耦合具体模型 SDK 或工具实现。
- `provider` 负责把内部 schema 翻译为外部模型 API，再把响应翻译回内部 schema。
- `tools` 负责真实世界动作，工具必须限制在工作区边界内。

## 开发流程

开发功能都必须遵守 docs-first 流程：

阅读教程中当前要实现的章节。
   > 教程原文为外部参考资料，不入库；以 `docs/` 下设计文档为准。
2. 先在 `docs/` 中新增或更新对应设计文档，写清：
   - 本章节目标
   - Python 版本的模块映射
   - 关键接口与数据结构
   - 实现步骤
   - 验证方式
3. 再修改代码。
4. 最后运行测试或 CLI smoke test。

不要跳过文档直接实现。

## 语言与文案

项目面向中文教程和中文使用者：

- 用户可见内容使用中文，包括 CLI 帮助、日志、错误提示、README、docs。
- Python 包名、类名、函数名、工具名保持英文，例如 `AgentEngine`、`ToolRegistry`、`read_file`、`list_dir`。
- 不要为了中文化而修改工具内部协议名或 schema 字段名。

## 当前包结构

```text
src/tiny_claw/
├── cli.py                  # CLI 入口组装层
├── __main__.py             # python -m tiny_claw 入口
├── config/                 # 环境变量加载等本地配置
├── engine/                 # 核心引擎层
│   ├── loop.py             # AgentEngine / Main Loop
│   └── reminder.py         # System Reminders（防死循环）
├── schema/                 # 公共数据结构层
│   └── message.py          # Role / Message / ToolCall / ToolResult / ToolDefinition
├── provider/               # LLM Provider 抽象与实现
│   ├── base.py             # LLMProvider 抽象接口
│   ├── mock.py             # 默认 MockProvider
│   ├── anthropic_provider.py
│   ├── openai_compatible.py
│   └── config.py
├── thinking/               # Two-Stage ReAct 的 Thinking 阶段
├── tools/                  # 工具与执行层
│   ├── registry.py
│   ├── read_file.py
│   └── list_dir.py
├── context/                # Prompt / AGENTS.md 加载等上下文工程
│   ├── composer.py         # System Prompt 组装
│   ├── skill.py            # Skill 渐进式加载
│   ├── compactor.py        # Context Compaction（阶梯降级防 OOM）
│   └── recovery.py         # Error Recovery（工具报错注入救援指南）
└── memory/                 # （预留：文件系统记忆层）
```

## 核心模块职责

### `engine`

`engine` 只负责 Harness 心跳循环：

- 初始化 system/user messages。
- 每轮可选执行 Thinking 阶段。
- 调用 Provider 生成 Action 响应。
- 如果有 ToolCall，交给 ToolRegistry 执行。
- 将 ToolResult 作为 Observation 追加回上下文。

`engine` 不应该：

- 解析具体模型 API 响应。
- 写 Anthropic/OpenAI/千问/智谱 SDK 逻辑。
- 了解具体工具参数细节。

### `schema`

`schema` 是项目内部统一协议，也就是上下文时间线的“统一血液”。

Provider、Engine、Tools 之间只能通过这些结构交互：

- `Role`
- `Message`
- `ToolCall`
- `ToolResult`
- `ToolDefinition`

新增 Provider 或工具时，优先适配这些结构，不要把厂商结构泄漏到 engine。

### `provider`

所有 Provider 必须实现：

```python
def generate(messages, available_tools) -> Message:
    ...
```

语义约定：

- `available_tools` 为空：Thinking 阶段，不向模型暴露工具。
- `available_tools` 非空：Action 阶段，可以向模型暴露工具。
- 返回值必须是内部 `Message`。
- 模型工具调用必须转换为内部 `ToolCall`。

当前 Provider：

- `mock`：默认 Provider，不依赖 API Key。
- `anthropic`：官方 Anthropic SDK，默认模型 `claude-opus-4-8`。
- `openai-compatible`：OpenAI 兼容协议，当前默认模型来自 `OPENAI_COMPATIBLE_MODEL`，代码默认值以 `src/tiny_claw/provider/config.py` 为准。
- `qwen`：千问快捷配置，复用 OpenAI 兼容 Provider。
- `minimax`：minimax 大模型，复用 OpenAI 兼容 Provider（`MINIMAX_API_KEY` / `MINIMAX_BASE_URL=https://api.minimaxi.com` / `MINIMAX_MODEL=MiniMax-M2.7`）。
- `deepseek`：DeepSeek，复用 OpenAI 兼容 Provider（`DEEPSEEK_API_KEY` / `DEEPSEEK_BASE_URL=https://api.deepseek.com` / `DEEPSEEK_MODEL=deepseek-chat`）。

新增 Provider 时：

- 优先新增配置函数到 `provider/config.py`。
- 若是 OpenAI 兼容协议，优先复用 `OpenAICompatibleProvider`。
- 不要让默认 `mock` 路径依赖第三方 SDK 或 API Key。
- 真实 Provider 的导入应保持延迟导入，避免未安装可选依赖时影响默认运行。

### `tools`

工具层负责动作执行和边界控制：

- 每个工具一个文件。
- 工具自己负责参数校验。
- 文件工具必须限制在 `work_dir` 内。
- Registry 只负责注册、暴露 schema、路由分发。

新增工具时：

- 实现 `BaseTool`。
- 在 CLI 组装处注册。
- 写测试覆盖成功路径和边界行为。

### `thinking`

Thinking 阶段用于 Two-Stage ReAct：

```text
Thinking: provider.generate(messages, [])
Action:   provider.generate(messages, available_tools)
```

默认开启，可以通过 CLI 参数关闭：

```bash
python main.py --no-thinking
```

## 启动方式

默认启动，不需要 API Key：

```bash
python main.py
```

读取文件：

```bash
python main.py --prompt "读取 README.md"
```

关闭 Thinking：

```bash
python main.py --no-thinking
```

使用 OpenAI 兼容 Provider：

```bash
python main.py --provider openai-compatible --prompt "列出文件"
```

使用千问：

```bash
python main.py --provider qwen --prompt "列出文件"
```

## 环境变量与 .env

项目根目录支持 `.env`，启动时会自动加载。

`.env` 不应提交到仓库，示例配置放在 `.env.example`。

常用配置：

```dotenv
# Anthropic
ANTHROPIC_API_KEY=
ANTHROPIC_BASE_URL=
ANTHROPIC_MODEL=claude-opus-4-8

# OpenAI 兼容 / 智谱
OPENAI_COMPATIBLE_API_KEY=
OPENAI_COMPATIBLE_BASE_URL=https://open.bigmodel.cn/api/paas/v4/
OPENAI_COMPATIBLE_MODEL=glm-4.7
ZHIPU_API_KEY=

# 千问
QWEN_API_KEY=
QWEN_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1
QWEN_MODEL=qwen-plus
```

注意：实际默认模型以 `src/tiny_claw/provider/config.py` 当前代码为准，不要凭记忆修改。

## 依赖安装

基础项目无强制外部 LLM SDK 依赖。

开发依赖：

```bash
python -m pip install -e ".[dev]"
```

OpenAI 兼容 / 智谱 / 千问：

```bash
python -m pip install -e ".[openai-compatible]"
```

Anthropic：

```bash
python -m pip install -e ".[anthropic]"
```

全部 LLM 可选依赖：

```bash
python -m pip install -e ".[llm]"
```

如果 `.venv` 中没有 pip：

```bash
python -m ensurepip --upgrade
python -m pip install --upgrade pip
```

## 验证命令

> **测试范围约定**：每完成一个功能改动，**只跑相关测试文件**，不要跑全量 `pytest`。
> 只有用户明确要求（CI / 提 PR / 收尾验证）才跑完整套件。这样可以让单次反馈循环保持在秒级。

只跑相关测试：

```bash
# 例如：改完 src/tiny_claw/context/compactor.py 后
PYTHONPATH=src python -m pytest tests/test_context_compactor.py -v
```

只跑某个 CLI smoke：

```bash
python main.py --provider mock --prompt "读取 README.md"
```

完整套件（仅在需要时跑）：

```bash
PYTHONPATH=src python -m pytest
```

真实 Provider 远程调用依赖用户 API Key 和额度，自动测试不要强依赖远程 API。

## 代码风格约定

- 优先修改现有文件，不要引入不必要的新抽象。
- 不要把厂商 SDK 对象传到 `engine`。
- 不要让测试依赖真实 API Key。
- 不要提交 `.env` 或真实密钥。
- 不要随意修改 `ref_docs/`，它是参考资料且被 git 忽略。
- 不要为了兼容未来假设添加复杂 fallback；先实现当前章节要求。
- 用户可见异常信息用中文。

## 已实现章节

当前已按 `ref_docs` 推进到：

- 01/02：核心 Agent Loop
- 03：Thinking 慢思考阶段 / Two-Stage ReAct
- 04：Provider 抽象与 Anthropic/OpenAI 兼容适配
- 05/06/07/08：工具注册与并发执行（read_file / write_file / bash / edit / list_dir / read_skill）
- 09/10：飞书集成、Reporter、PromptComposer 与 Skill 渐进式加载
- 11：Session 物理隔离与 Working Memory 截断
- 12：Context Compaction（阶梯降级：远期 Masking + 短期 Head-Tail Truncation）
- 13：Plan Mode（状态外部化：PLAN.md / TODO.md 断点续传）
- 14：Error Recovery（工具报错时注入"系统救援指南"）
- 15：System Reminders（连续失败 N 次时注入"打断 User 消息"防死循环）
- 16：Middleware + Approval（高危命令拦截 + 飞书/CLI 人工审批）
- 16 拓展：.claw/permissions.yaml（可配置 + 热加载的权限规则）

> **模块归属说明**：
> - `schema/`：跨子模块共享的"协议层"（Message、Role、ToolCall、**PermissionAction**）
> - `human_in_the_loop/`：**人机协同**集中地（Middleware / Approval / Permissions / HumanChannel）
> - `tools/`：工具实现（bash/edit_file/...）和**薄壳 Registry**（只做"工具路由+执行"）
> - Registry 不知道 approval/permissions 的存在，通过 `set_middleware_chain` 注入
> - Reporter 抽象是"单向事件流"，与"双向人类通道（HumanChannel）"解耦
> - 唯一顶层放的是 `schema/`（多个子模块同时引用的协议）

后续继续按 `ref_docs` 顺序推进。每一章先写 `docs/`，再实现代码；改完后**只跑相关测试文件**。

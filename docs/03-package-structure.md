# 项目包结构规划

本文说明 `py-tiny-claw` 的 Python 包结构，为后续按 `ref_docs` 逐章扩展做准备。

## 目标

当前项目已经跑通 01/02 章的核心 Agent Loop。为了后续继续实现 Provider、ToolRegistry、Thinking、Context、Memory、Middleware、Tracing 等能力，需要把核心模块从单文件整理为稳定包结构。

## 包结构

```text
src/tiny_claw/
├── cli.py                  # CLI 入口组装层
├── __main__.py             # python -m tiny_claw 入口
├── engine/                 # 核心引擎层
│   ├── __init__.py
│   └── loop.py             # AgentEngine / Main Loop
├── schema/                 # 公共数据结构层
│   ├── __init__.py
│   └── message.py          # Role / Message / ToolCall / ToolResult / ToolDefinition
├── provider/               # LLM Provider 抽象与实现
│   ├── __init__.py
│   ├── base.py             # LLMProvider 抽象接口
│   └── mock.py             # 当前阶段的 MockProvider
├── tools/                  # 工具与执行层
│   ├── __init__.py
│   ├── registry.py         # BaseTool / ToolRegistry
│   ├── read_file.py
│   └── list_dir.py
├── context/                # 上下文工程层
│   ├── __init__.py
│   └── prompt.py           # system prompt / AGENTS.md 加载
└── memory/                 # 文件系统记忆层
    ├── __init__.py
    └── filesystem.py
```

## 包职责

### `engine`

只负责 Harness 的心跳循环：

- 维护上下文消息列表。
- 调用 Provider 进行推理。
- 将模型 ToolCall 交给 ToolRegistry。
- 将 ToolResult 作为 Observation 追加回上下文。

它不解析具体工具参数，也不关心真实模型 API 协议。

### `schema`

定义项目内部统一协议，也就是 ref_docs 中的“统一血液”：

- `Role`
- `Message`
- `ToolCall`
- `ToolResult`
- `ToolDefinition`

未来无论接入 Claude、OpenAI 兼容 API，还是本地模型，都先适配成这些结构。

### `provider`

封装大模型接入层：

- `base.py` 定义统一抽象接口。
- `mock.py` 用于本地验证 Agent Loop。
- 后续可以新增 `openai.py`、`anthropic.py`、`zhipu.py`。

### `tools`

提供 Agent 改变或观察外部世界的能力：

- `registry.py` 负责工具注册、schema 暴露、路由分发。
- 每个具体工具一个文件。
- 工具自己负责参数校验和工作区边界。

### `context`

负责上下文工程能力，后续会继续扩展：

- Prompt 组装。
- AGENTS.md 加载。
- Context Compaction。
- Error Recovery。
- System Reminders。

### `memory`

负责文件系统状态外部化，后续承载：

- PLAN.md
- TODO.md
- Session 状态
- WorkingMemory

## 导入约定

对外导入尽量使用包入口：

```python
from tiny_claw.engine import AgentEngine
from tiny_claw.provider import MockProvider
from tiny_claw.schema import Message, ToolCall
```

包内部可以使用相对导入，避免文件路径调整影响外部使用方。

## 本次重组验证

```bash
PYTHONPATH=src python -m pytest
PYTHONPATH=src python -m tiny_claw --prompt "list files" --dir .
```

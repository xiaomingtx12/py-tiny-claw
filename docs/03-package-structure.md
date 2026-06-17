# 项目包结构规划

## 问题

核心 Agent Loop 跑通后，所有能力都堆在单文件里会迅速失控：

- Provider、ToolRegistry、Thinking、Context、Memory、Middleware、Tracing 等模块会同时增长
- 单文件的导入路径、循环引用、职责边界会越来越难维护
- 新增能力时容易污染不相关的代码

需要一个稳定、可扩展的包结构，把"主循环"、"上下文工程"、"工具层"、"模型适配层"、"记忆层"从一开始就在物理上分开。

## 解决方案

采用按职责切分的 Python 包结构：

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

## 各包职责

### `engine`

只负责 Harness 的心跳循环：

- 维护上下文消息列表
- 调用 Provider 进行推理
- 将模型 ToolCall 交给 ToolRegistry
- 将 ToolResult 作为 Observation 追加回上下文

它不解析具体工具参数，也不关心真实模型 API 协议。

### `schema`

定义项目内部统一协议：

- `Role`
- `Message`
- `ToolCall`
- `ToolResult`
- `ToolDefinition`

无论接入 Claude、OpenAI 兼容 API，还是本地模型，都先适配成这些结构。Provider、Engine、Tools 之间只能通过这些结构交互。

### `provider`

封装大模型接入层：

- `base.py` 定义统一抽象接口
- `mock.py` 用于本地验证 Agent Loop
- 后续按需新增 `openai.py`、`anthropic.py`、`zhipu.py`

### `tools`

提供 Agent 改变或观察外部世界的能力：

- `registry.py` 负责工具注册、schema 暴露、路由分发
- 每个具体工具一个文件
- 工具自己负责参数校验和工作区边界

### `context`

负责上下文工程能力：

- Prompt 组装
- AGENTS.md 加载
- Context Compaction
- Error Recovery
- System Reminders

### `memory`

负责文件系统状态外部化，承载：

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

## 验证方式

```bash
PYTHONPATH=src python -m pytest
PYTHONPATH=src python -m tiny_claw --prompt "list files" --dir .
```

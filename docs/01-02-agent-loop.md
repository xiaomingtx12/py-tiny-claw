# 01/02 Agent Loop 初始化

本文对应 `ref_docs` 的 01、02 章节，目标是把 Python 版 `py-tiny-claw` 的核心 Harness 骨架和 Agent Main Loop 跑起来。

## 章节目标

01 章强调 Harness 与传统 Agent Framework 的区别：

- 不用静态 DAG 编排业务流程。
- 代码只提供运行时环境、工具边界和上下文维护。
- 大模型通过上下文和工具列表自主决定下一步。

02 章落到核心实现：

- 定义统一消息结构。
- 抽象 LLM Provider。
- 抽象 Tool Registry。
- 实现 ReAct 风格 Main Loop：Reason -> Act -> Observe -> Continue。

## Python 模块映射

| ref_docs 概念 | Python 模块 | 说明 |
| --- | --- | --- |
| `schema.Message` | `src/tiny_claw/schema.py` | 上下文时间线中的消息结构 |
| `schema.ToolCall` | `src/tiny_claw/schema.py` | 模型请求执行的工具调用 |
| `schema.ToolResult` | `src/tiny_claw/schema.py` | 工具执行后的观察结果 |
| `provider.LLMProvider` | `src/tiny_claw/provider.py` | 大模型统一接口 |
| `tools.Registry` | `src/tiny_claw/tools/registry.py` | 工具注册、暴露与分发 |
| `engine.AgentEngine` | `src/tiny_claw/engine.py` | 核心 Main Loop |
| `cmd/claw/main.go` | `src/tiny_claw/cli.py` | Python CLI 入口 |

## 核心数据流

1. CLI 接收用户任务和工作区路径。
2. CLI 初始化 Provider、ToolRegistry、AgentEngine。
3. Engine 初始化上下文：
   - system message
   - user prompt
4. Engine 每轮执行：
   - 获取可用工具定义。
   - 调用 Provider 生成 assistant message。
   - 将 assistant message 追加到上下文。
   - 如果没有 tool calls，则任务结束。
   - 如果存在 tool calls，则交给 ToolRegistry 执行。
   - 将每个 ToolResult 封装为 observation message 追加回上下文。
5. 下一轮 Provider 基于更新后的上下文继续推理。

## 本阶段实现范围

为了先跑通核心循环，本阶段使用 `MockProvider`，不接入真实 LLM API。

`MockProvider` 的行为：

- 第一轮根据用户 prompt 请求调用 `read_file` 或 `list_dir`。
- 第二轮接收工具观察结果并输出最终文本。

本阶段工具：

- `read_file`：读取工作区内文本文件。
- `list_dir`：列出工作区内目录内容。

## 边界要求

- Main Loop 不关心具体工具参数解析。
- Main Loop 不关心具体 Provider 协议。
- 工具必须限制在工作区内运行。
- 上下文是唯一的循环状态载体。

## 验证方式

运行测试：

```bash
PYTHONPATH=src python -m pytest
```

运行 CLI：

```bash
PYTHONPATH=src python -m tiny_claw --prompt "list files" --dir .
PYTHONPATH=src python -m tiny_claw --prompt "read README.md" --dir .
```

预期结果：

- CLI 打印 turn 日志。
- 第一轮 assistant 请求工具。
- 工具执行结果作为 observation 进入上下文。
- 第二轮 assistant 输出最终结果并退出循环。

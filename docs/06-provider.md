# 04 Provider 适配层

本文对应 `ref_docs` 第 04 章：抽象 Provider 接口，适配 Claude 与 OpenAI 兼容大模型。

## 章节目标

前面章节已经跑通了：

- Main Loop
- Two-Stage ReAct
- Thinking 阶段
- MockProvider
- ToolRegistry

第 04 章的目标是把“大脑”从 `MockProvider` 扩展为可插拔 Provider：

- Main Loop 只认识项目内部的 `schema.Message`、`ToolCall`、`ToolDefinition`。
- 不在 `engine` 中写任何厂商 SDK 逻辑。
- Provider 负责把内部 schema 翻译成外部模型 API 格式，再把外部响应翻译回内部 schema。

## Python 模块映射

| ref_docs 概念 | Python 模块 | 说明 |
| --- | --- | --- |
| `LLMProvider` | `src/tiny_claw/provider/base.py` | Provider 抽象接口 |
| `mockProvider` | `src/tiny_claw/provider/mock.py` | 本地无 API Key 验证用 Provider |
| `ClaudeProvider` | `src/tiny_claw/provider/anthropic_provider.py` | 基于官方 Anthropic Python SDK |
| `OpenAIProvider` | `src/tiny_claw/provider/openai_compatible.py` | 基于 OpenAI 兼容协议 |
| Provider 选择 | `src/tiny_claw/cli.py` | 通过 `--provider` 参数选择 |

## Provider 契约

所有 Provider 必须实现：

```python
def generate(
    messages: Sequence[Message],
    available_tools: Sequence[ToolDefinition],
) -> Message:
    ...
```

语义约定：

- `available_tools` 为空：当前是 Thinking 阶段，Provider 不应向模型暴露工具。
- `available_tools` 非空：当前是 Action 阶段，Provider 可以向模型暴露工具。
- 返回值必须是内部 `Message`。
- 如果模型返回工具调用，必须填充 `Message.tool_calls`。

## Anthropic Provider 设计

使用官方 Python SDK：

```bash
pip install anthropic
```

环境变量：

```bash
ANTHROPIC_API_KEY=...
```

默认模型：

```text
claude-opus-4-8
```

关键翻译规则：

| 内部结构 | Anthropic Messages API |
| --- | --- |
| `Role.SYSTEM` | `system=` 参数 |
| 普通 `Role.USER` | `{"role": "user", "content": text}` |
| `Role.ASSISTANT` 文本 | `{"role": "assistant", "content": [{"type": "text", ...}]}` |
| `ToolCall` | assistant content 中的 `tool_use` block |
| `ToolResult` | user content 中的 `tool_result` block |
| `ToolDefinition` | `tools=[{"name", "description", "input_schema"}]` |

注意：

- 使用官方 `anthropic` SDK，不使用 OpenAI 兼容 shim 调 Claude。
- 新模型默认使用 `thinking={"type": "adaptive"}`。
- 本项目已经在 Harness 层实现了自有 Thinking 阶段；真实 Anthropic Provider 的 adaptive thinking 是模型侧能力，两者并不冲突，但为了最小实现，先仅在请求层支持开关。

## OpenAI 兼容 Provider 设计

使用 OpenAI 兼容协议，适配智谱、DeepSeek、本地 OpenAI-compatible 服务等。

依赖：

```bash
pip install openai
```

环境变量：

```bash
OPENAI_COMPATIBLE_API_KEY=...
OPENAI_COMPATIBLE_BASE_URL=...
OPENAI_COMPATIBLE_MODEL=...
```

也保留智谱快捷环境变量：

```bash
ZHIPU_API_KEY=...
```

如果没有指定 `OPENAI_COMPATIBLE_BASE_URL`，可以使用智谱默认端点：

```text
https://open.bigmodel.cn/api/paas/v4/
```

## CLI 选择方式

默认仍使用 MockProvider，保证项目开箱即跑：

```bash
python main.py
```

启用 Anthropic Provider：

```bash
python main.py --provider anthropic --prompt "列出文件"
```

启用 OpenAI 兼容 Provider：

```bash
python main.py --provider openai-compatible --model glm-4.5-air --prompt "列出文件"
```

## 本阶段实现范围

本阶段实现 Provider 适配层和模块结构，但保持默认路径不依赖外部 API Key。

验证重点：

- MockProvider 默认路径继续可运行。
- Anthropic/OpenAI 兼容 Provider 模块可以导入。
- 缺少对应 SDK 或 API Key 时，只有用户显式选择该 Provider 才报清晰错误。
- 测试不依赖真实 API。

## 后续扩展

后续章节可以继续增强：

- streaming
- usage/cost 统计
- provider 级错误恢复
- token counting
- 上下文压缩
- 多 Provider fallback

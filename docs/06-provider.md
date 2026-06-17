# 04 Provider 适配层

## 问题

Main Loop、Two-Stage ReAct、Thinking 阶段、MockProvider、ToolRegistry 都已就位，但"大脑"还停留在 `MockProvider`。直接接入真实模型 API 会带来两个风险：

- Main Loop 被厂商 SDK 污染，Harness 退化为某个模型的胶水代码
- 切换模型时需要重写大量 Provider 翻译逻辑

需要一个抽象层把"内部 schema"和"外部模型 API"完全解耦。

## 解决方案

`engine` 内部只认识项目自己的 `schema.Message`、`ToolCall`、`ToolDefinition`；Provider 负责把内部 schema 翻译成外部模型 API 格式，再把外部响应翻译回内部 schema。`provider` 目录下按厂商拆文件，CLI 通过 `--provider` 切换。

```text
LLMProvider（抽象接口）
   ├── MockProvider             # 本地无 API Key 验证
   ├── AnthropicProvider        # Anthropic Python SDK
   └── OpenAICompatibleProvider  # OpenAI 兼容协议（智谱/DeepSeek/千问）
```

## Python 模块映射

| ref_docs 概念 | Python 模块 | 说明 |
| --- | --- | --- |
| `LLMProvider` | `src/tiny_claw/provider/base.py` | Provider 抽象接口 |
| `MockProvider` | `src/tiny_claw/provider/mock.py` | 本地无 API Key 验证用 Provider |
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

- `available_tools` 为空：当前是 Thinking 阶段，Provider 不应向模型暴露工具
- `available_tools` 非空：当前是 Action 阶段，Provider 可以向模型暴露工具
- 返回值必须是内部 `Message`
- 如果模型返回工具调用，必须填充 `Message.tool_calls`

## Anthropic Provider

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

- 使用官方 `anthropic` SDK，不使用 OpenAI 兼容 shim 调 Claude
- 新模型默认使用 `thinking={"type": "adaptive"}`
- Harness 层实现了自有 Thinking 阶段；真实 Anthropic Provider 的 adaptive thinking 是模型侧能力，两者不冲突，但当前实现仅在请求层支持开关

## OpenAI 兼容 Provider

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

如果没有指定 `OPENAI_COMPATIBLE_BASE_URL`，使用智谱默认端点：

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

## 设计决策

### 默认路径不依赖 API Key

MockProvider 默认路径必须不依赖外部 SDK 或 API Key，clone 下来即跑。

### 真实 Provider 延迟导入

Anthropic / OpenAI SDK 走延迟导入，未安装可选依赖时不影响 `mock` 路径。

### 验证重点

- MockProvider 默认路径可运行
- Anthropic / OpenAI 兼容 Provider 模块可以导入
- 缺少对应 SDK 或 API Key 时，只有用户显式选择该 Provider 才报清晰错误
- 测试不依赖真实 API

## 演进方向

- streaming
- usage / cost 统计
- provider 级错误恢复
- token counting
- 上下文压缩
- 多 Provider fallback

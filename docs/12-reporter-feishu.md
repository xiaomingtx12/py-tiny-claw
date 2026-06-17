# 09 Reporter 解耦与事件驱动交互

## 问题

引擎在运行时使用 `print()` 直接输出日志——如果部署到飞书/钉钉后台，用户看不到这些输出。即使强行把 `print` 重定向到飞书 SDK，也会带来两个更深的问题：

- 引擎与终端输出格式耦合
- 同一段代码无法在终端、飞书、钉钉、Slack 等多渠道复用

## 解决方案

引擎只负责调度和推理，在生命周期节点向外部"广播"事件。谁来接收事件（终端/飞书/WebSocket/钉钉），完全由外部注入的 Reporter 决定。这就像 Linux 内核不关心输出到显示器还是串口——不同的 Console Driver 处理不同设备。

```text
AgentEngine
  ├─ on_thinking()         ← Thinking 阶段开始
  ├─ on_tool_call(...)     ← 模型决定调用工具
  ├─ on_tool_result(...)   ← 工具执行结果
  └─ on_message(...)       ← 阶段总结或最终回复
```

## Python 模块映射

| ref_docs 概念 | Python 模块 | 说明 |
| --- | --- | --- |
| `Reporter` 接口 | `tiny_claw.engine.reporter` | 4 个生命周期回调的抽象基类（ABC） |
| `TerminalReporter` | `tiny_claw.engine.reporter` | 将事件打印到终端，保持 CLI 模式 |
| `FeishuReporter` | `tiny_claw.feishu.reporter` | 将事件通过飞书 OpenAPI 发送给用户 |
| Webhook 模式入口 | `tiny_claw.feishu.bot` | `FeishuBot.create_app()` 返回 FastAPI app |
| WebSocket 模式入口 | `tiny_claw.feishu.bot` | `FeishuBot.create_ws_client()` 返回 `lark_oapi.ws.Client` |
| 引擎 Run 签名扩展 | `tiny_claw.engine.loop` | `run()` 新增可选 `reporter` 参数 |

## Reporter 接口设计

```python
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any


class Reporter(ABC):
    """Agent 引擎向外界输出信息的抽象接口。

    注入不同实现即可切换 CLI、飞书、钉钉、WebSocket 等交互渠道。
    """

    @abstractmethod
    def on_thinking(self) -> None:
        """模型开始慢思考（Thinking 阶段）时调用。"""
        ...

    @abstractmethod
    def on_tool_call(self, tool_name: str, arguments: dict[str, Any]) -> None:
        """模型决定调用工具时调用。"""
        ...

    @abstractmethod
    def on_tool_result(self, tool_name: str, output: str, is_error: bool) -> None:
        """工具执行完毕返回结果时调用。"""
        ...

    @abstractmethod
    def on_message(self, content: str) -> None:
        """模型输出纯文本回答（阶段总结或最终回复）时调用。"""
        ...
```

## TerminalReporter 实现

```python
class TerminalReporter(Reporter):
    """CLI 模式：将引擎事件打印到 stdout。"""

    def on_thinking(self) -> None:
        print("[思考中...]")

    def on_tool_call(self, tool_name: str, arguments: dict[str, Any]) -> None:
        print(f"[工具:{tool_name}] 调用，参数={arguments}")

    def on_tool_result(self, tool_name: str, output: str, is_error: bool) -> None:
        status = "失败" if is_error else "成功"
        display = output if len(output) <= 200 else output[:200] + "... (已截断)"
        print(f"[工具:{tool_name}] {status}，结果: {display}")

    def on_message(self, content: str) -> None:
        print(f"[助手] {content}")
```

## 引擎改造点

`AgentEngine.run()` 的所有 `print()` 替换为 Reporter 回调，同时保留 `print()` 作为 fallback（当 reporter 为 None 时退化为终端输出，保证向后兼容）：

```python
def run(self, user_prompt: str, reporter: Reporter | None = None) -> list[Message]:
    # fallback: 无 reporter 时使用 TerminalReporter
    if reporter is None:
        reporter = TerminalReporter()

    # 日志级别信息（不面向用户）保留 print
    # 面向用户的状态推送使用 reporter
    reporter.on_thinking()
    reporter.on_tool_call(call.name, call.arguments)
    reporter.on_tool_result(call.name, result.output, result.is_error)
    reporter.on_message(response.content)
```

### 改造原则

- **日志 vs 事件**：`print()` 保留给调试日志（如 "[引擎] 第 N 轮开始"），Reporter 负责面向用户的状态推送
- **截断保护**：`on_tool_result` 中输出超过 200 字符时截断，避免飞书消息过长被拒（传给模型的底层数据仍保持完整）
- **向后兼容**：`reporter` 参数默认 `None`，自动 fallback 到 `TerminalReporter`，现有代码无需修改

## 飞书集成方案

Python 版本的飞书接入支持两种模式，共用同一套 Reporter 和事件处理逻辑。

### 模式对比

| | Webhook 回调 | WebSocket 长连接 |
| --- | --- | --- |
| 连接方向 | 飞书服务器 → 你的服务 | 你的服务 → 飞书服务器 |
| 需要公网 IP | ✅ 必须 | ❌ 不需要 |
| 需要 ngrok | ✅ 本地开发必备 | ❌ 不需要 |
| 连接方式 | 短连接，每次事件一个 HTTP POST | 长连接，复用一条 TCP |
| 适用场景 | 生产环境有公网 IP | 本地开发/内网部署 |

### 架构统一

两种模式共用同一套组件，只是"消息如何到达"的方式不同：

```
                          ┌─ Webhook 模式: FastAPI + /webhook/event 路由
用户发消息 → 飞书服务器 ──┤
                          └─ WS 模式: lark_oapi.ws.Client 长连接
                                          │
                                          ▼
                              EventDispatcherHandler（同一套事件分发）
                                          │
                                          ▼
                              FeishuBot._on_message()
                                          │
                                          ▼
                              engine.run(prompt, reporter=FeishuReporter(...))
                                          │
                                          ▼
                              lark.im.v1.message.create()（飞书 REST API 发消息）
```

`FeishuReporter` 始终调用 `lark.im.message.create()` 发送消息，与入站模式无关。

### Webhook 模式

```
用户发消息 → 飞书 Webhook → FastAPI → Lark SDK 解析事件 → engine.run(...)
```

需要公网 IP 或 ngrok 穿透。启动命令：

```bash
python main.py --mode feishu --provider openai-compatible --port 48080
```

### WebSocket 长连接模式

```
用户发消息 → 飞书服务器 ──WebSocket──→ lark_oapi.ws.Client → engine.run(...)
```

服务主动连接飞书，不需要公网地址。启动命令：

```bash
python main.py --mode feishu-ws --provider openai-compatible
```

内部使用 `lark_oapi.ws.Client`（飞书 SDK 内置），传入与 Webhook 模式完全相同的 `EventDispatcherHandler`，事件处理逻辑零改动。SDK 内置了自动重连（`auto_reconnect=True`）和心跳保活。具体接入步骤与 Go 版一致（创建应用 → 配置权限 → 获取凭证 → 填写回调地址）。

## 演进方向

Reporter 接口的引入为后续功能铺平了道路：

- **飞书交互卡片审批**：高危命令执行前弹出 Approve 卡片，Reporter 可扩展 `on_approval_request` 回调
- **Subagent 任务委派**：子任务的事件通过 Reporter 链路透传，父 Agent 能感知子 Agent 的状态
- **Token 消耗追踪**：Reporter 可扩展 `on_token_usage` 回调，实时汇报成本和耗时

## 常见问题与解决方案

### 1. 消息重复触发

**现象**：飞书 WebSocket 模式下，发一条消息后 `_on_message` 被调用两次，引擎跑了两次 ReAct。

**原因**：飞书 SDK 的 WebSocket 推送可能对同一条消息推送多次，SDK 本身不做去重。

**解决**：`FeishuBot` 内部维护 `_seen_ids: set[str]`，收到消息时先通过 `message_id` 去重，已处理过的直接 `return`。为防止 set 无限增长，超过 10000 条时清空。

### 2. Reporter 消息轰炸

**现象**：`FeishuReporter` 把每一轮的 Thinking、ToolCall、ToolResult 都推送到飞书对话框，用户问一句话会收到五六条消息刷屏。

**解决**：`FeishuReporter` 改为**只发送最终回答**（`on_message` 调用 `_send_msg`），`on_thinking`、`on_tool_call`、`on_tool_result` 改为仅写日志（`logger.info` / `logger.warning`）。原则：面向用户的消息只发最终结果，过程信息留在服务端日志。

### 3. 模型跑偏（上下文污染）

**现象**：处理第一条消息时模型正确回答了问题，但随后几轮开始跑偏，比如自己去"阅读 AGENTS.md 然后自学总结第06章内容"。

**原因**：模型在一条消息的处理过程中，阅读了 AGENTS.md 等大文件后上下文窗口被大量文档内容占据，模型的"注意力"从回答问题转向了对文档内容的总结和延伸。

**缓解策略**：当前引擎层面不做干预——这是模型自身的决策行为，符合 YOLO 哲学（模型自行决定需要读什么、读到什么程度）。如果后续需要控制，可在 System Prompt 中加入更明确的指令约束（如"只回答用户问题，不要自行延伸阅读无关文档"）。更深度的解决方案见 Context Compaction 章节。

## 验证方式

### 单元测试（MockProvider）

```bash
python -m pytest tests/ -v
```

新增测试用例：

| 测试 | 覆盖点 |
| --- | --- |
| `test_reporter_receives_lifecycle_events` | 自定义 Reporter 捕获所有 4 类回调事件，验证调用次数和参数 |
| `test_terminal_reporter_fallback` | reporter=None 时不报错，引擎正常运行 |
| `test_reporter_truncates_long_output` | on_tool_result 对大输出截断至 200 字符 |

### CLI Smoke Test（MockProvider）

```bash
# 默认使用 TerminalReporter
python main.py --provider mock --prompt "读取 README.md" --dir .

# 预期输出包含 [助手] 前缀（来自 Reporter）而非原始 print 格式
```

### 真实模型测试

```bash
# 智谱 GLM
python main.py --provider openai-compatible --model glm-4.5-air \
  --prompt "读取 README.md 文件内容并总结" --dir .

# 千问
python main.py --provider qwen \
  --prompt "列出当前目录文件" --dir .

# Anthropic
python main.py --provider anthropic \
  --prompt "读取 pyproject.toml" --dir .
```

**关键观察点**：输出中应出现 `[思考中...]`、`[工具:xxx]`、`[助手]` 等 Reporter 格式的标记，而非原始的 `print()` 样式。

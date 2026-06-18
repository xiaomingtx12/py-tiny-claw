# 03 Thinking 慢思考阶段

## 问题

基础 Agent Loop 在每轮直接把工具列表交给模型，模型容易"看到工具就行动"，缺少规划。这种行为在多步骤任务里表现为：

- 模型跳过任务拆解直接调用工具
- 中间步骤的"我接下来要做什么"没有被显式记录
- 单次 Provider 调用既要做规划又要做行动，单条 context 容易被工具 schema 抢占注意力

## 解决方案

把每轮循环拆成两个物理隔离的阶段：

1. **Thinking 阶段**：不提供任何工具 Schema，强制模型只能输出文本规划
2. **Action 阶段**：重新提供工具 Schema，让模型基于刚才的规划发起工具调用或输出最终结果

这就是 Two-Stage ReAct。

```text
Turn N 开始
  -> Phase 1: Thinking
       provider.generate(messages, [], tool_choice="none")
       得到 thinking trace（DeepSeek 实际输出第一人称回答风格，不一定是规划）
       ThinkingStage 后处理：strip_dsml + extract_planned_tool_calls
       session.append(thinking)                # 持久化到 Session 历史
       # 注意：不 append 到 context_history（DeepSeek 协议层 hack，喂回会自问自答）
  -> Phase 2: Action
       context_history = [system, ...working_memory]   # 不含 thinking content
       if thinking.planned_tool_calls:
         context_history.append(plan_hint)             # 注入结构化规划信号
       provider.generate(context_history, available_tools)
       得到最终文本或 tool calls
  -> 如果没有 tool calls：结束
  -> 如果有 tool calls：执行工具并追加 observation
  -> 下一轮
```

## Python 模块映射

| ref_docs 概念 | Python 模块 | 说明 |
| --- | --- | --- |
| `EnableThinking` | `AgentEngine.enable_thinking` | 是否启用慢思考阶段 |
| Thinking Phase | `tiny_claw.thinking.ThinkingStage` | 封装无工具推理调用（`tool_choice="none"`）|
| DSML 提取 | `tiny_claw.thinking.dsml.extract_planned_tool_calls` | 从 thinking.content 提取伪 tool_call |
| DSML 清洗 | `tiny_claw.thinking.dsml.strip_dsml` | 脱掉 DSML 标记，便于持久化 |
| 规划字段 | `tiny_claw.schema.Message.planned_tool_calls` | Thinking→Action 结构化规划传递 |
| Action Phase | `AgentEngine.run()` | 恢复工具列表后的行动阶段（注入 plan hint）|
| `tool_choice` 参数 | `tiny_claw.provider.ToolChoice` | `"auto"` / `"none"` / `"any"` |
| Mock Provider 区分阶段 | `provider/mock.py` | `available_tools` 为空时返回思考文本 |

## 设计决策

### 独立 `thinking` 包

把 Thinking 单独拆包，便于扩展自省、审查、压缩和 Plan Mode：

```text
src/tiny_claw/thinking/
├── __init__.py
├── stage.py        # ThinkingStage：调 provider + 后处理
└── dsml.py         # DSML 标记提取 / 清洗
```

`AgentEngine` 只负责调度，`ThinkingStage` 负责执行无工具推理 + DSML 后处理。

### 关键代码位置

- **ThinkingStage 后处理**：[src/tiny_claw/thinking/stage.py](../../src/tiny_claw/thinking/stage.py) `ThinkingStage.run()`
  ```python
  raw = self.provider.generate(messages, [], tool_choice="none")
  planned = extract_planned_tool_calls(raw.content) if raw.content else []
  cleaned_content = strip_dsml(raw.content) if raw.content else ""
  return Message(role=..., content=cleaned_content, planned_tool_calls=planned or None)
  ```
- **Engine 注入 plan hint**：[src/tiny_claw/engine/loop.py](../../src/tiny_claw/engine/loop.py) `run_once()`
  ```python
  action_context = list(context_history)
  if self.enable_thinking and thinking.planned_tool_calls:
      action_context.append(Message(role=Role.SYSTEM, content=_format_plan_hint(...)))
  ```
- **Provider 透传 tool_choice**：[src/tiny_claw/provider/openai_compatible.py](../../src/tiny_claw/provider/openai_compatible.py) `OpenAICompatibleProvider.generate()`

### Thinking Trace 的实际作用

Thinking 阶段不传 tools，强制模型做"无干扰规划"。**规划信号通过结构化字段传给 Action**
（`planned_tool_calls`），**thinking content 不喂 Action**——因为 DeepSeek / Qwen 在
`tool_choice="none"` 下**直接生成第一人称回答风格**内容，喂回 Action 会导致"自问自答"。

**真实模型测试发现**（2026-06-18 复盘）：

```text
thinking 阶段（tool_choice="none" + 不传 tools）调 DeepSeek，
DeepSeek 实际返回：content="我注意到你刚刚提到想测试我的上下文记忆能力..."
                  ← 第一人称回答风格，不是规划
                  ← 没有 DSML 标记（tool_choice="none" 抑制了）
                  ← strip_dsml 无事可做
```

我之前假设的"DSML 污染"是错的——`tool_choice="none"` 已经抑制了 DSML，但**模型仍然
会输出第一人称回答**。这个 content 喂回 Action 上下文后，Action 模型看到"上一轮
Assistant 已发消息"，**继续用第一人称回答**——形成"自问自答"。

**真正的修复**：

1. **thinking content 不喂 Action**（删除 `context_history.append(thinking)`）
2. **规划信号通过 `planned_tool_calls` 结构化字段单独传递**（plan hint 注入 Action system message）
3. **strip_dsml 仍然保留**——作为"以防 DSML 仍出现"的兜底（用 `tool_choice="none"` 后基本不会触发，但 belt-and-suspenders 防护）

完整传递链路（**与 ref_docs 11、12 教程原意有差异**，因 DeepSeek 协议层 hack）：

```text
Phase 1: Thinking
  provider.generate(messages, [], tool_choice="none")
       ↓ raw response.content 是第一人称回答风格（不一定是规划）
  ThinkingStage 后处理：
    1. planned = extract_planned_tool_calls(content)  # 提取可能存在的 DSML 伪 tool_call
    2. cleaned = strip_dsml(content)                    # 兜底剥 DSML 标记
  返回 Message(role=ASSISTANT, content=cleaned, planned_tool_calls=planned)
       ↓
  session.append(thinking)               # 持久化到 Session 历史

Phase 2: Action
  context_history = [system, ...working_memory]   # 不含 thinking content
  if thinking.planned_tool_calls:
    context_history.append(system_hint)             # 注入结构化规划信号
  provider.generate(context_history, tools)
```

### Thinking Trace 的真正价值

1. **规划信号传递（结构化）**：`planned_tool_calls` 作为 system hint 注入 Action 上下文
2. **审计 / 调试**：Session 历史里能查到 thinking（含第一人称回答风格内容）
3. **跨轮次弱记忆**：长会话偶尔被 `working_memory(limit=6)` 取到

**为什么不喂回 thinking.content**（**与 ref_docs 11、12 教程的差异**）：
- ref_docs 教程用智谱 GLM / Claude 等**原生支持 thinking 协议**的模型
  → content 里**只有**"规划"内容（不是回答）
  → 直接喂回 Action 没问题
- py-tiny-claw 用 DeepSeek / Qwen 等**没有 thinking 协议**的模型
  → `tool_choice="none"` 抑制了 DSML，但模型**直接生成第一人称回答**
  → 喂回 Action 会"自问自答"

**当前结论（2026-06-18 真实模型复盘）**：
- thinking content **不**喂 Action（防第一人称污染）
- 规划信号通过 `planned_tool_calls` 字段 + plan hint 注入
- strip_dsml 兜底（防未来 DSML 协议层变化）
- 与 ref_docs 教程行为**有差异**——这是 py-tiny-claw 用 DeepSeek 的协议层适配

### 是否默认开启

默认开启 Thinking。CLI 提供 `--no-thinking` 参数关闭。

## MockProvider 行为

`available_tools` 为空时，说明当前是 Thinking 阶段：

- 返回纯文本规划
- 不返回 tool calls

`available_tools` 非空时，说明当前是 Action 阶段：

- 根据用户任务或观察结果返回工具调用或最终答案

## 验证方式

### 1. 单元测试（MockProvider，必跑）

```bash
pytest tests/test_thinking_planning.py -v
```

新增 / 覆盖测试：

| 测试 | 验证内容 |
|------|---------|
| `test_extract_planned_tool_calls_returns_two_calls` | 从 DSML 提取多个 tool_call |
| `test_extract_planned_tool_calls_handles_numeric_args` | `string="false"` 参数 JSON 解析 |
| `test_strip_dsml_removes_block` | DSML 块从 content 中脱掉 |
| `test_thinking_stage_passes_tool_choice_none_to_provider` | `tool_choice="none"` 透传 |
| `test_thinking_stage_extracts_planned_tool_calls_from_dsml` | ThinkingStage 后处理提取 plan |
| `test_thinking_stage_no_planned_calls_when_no_dsml` | 无 DSML 时 `planned_tool_calls=None` |
| `test_mock_provider_accepts_tool_choice_none` | MockProvider 接受新参数 |
| `test_engine_injects_plan_hint_into_action_context` | 端到端：plan 注入 Action 上下文 |
| `test_engine_skips_plan_hint_when_thinking_disabled` | 关闭 thinking 时无 plan 注入 |

### 2. CLI Smoke Test

```bash
python main.py --provider mock --prompt "读取 README.md" --dir .

# 观察：日志中应当出现 [思考→规划] 提取到 N 个计划工具调用: [...]
```

### 3. 真实模型测试

```bash
# DeepSeek / Qwen：验证 tool_choice="none" + DSML 提取后，Action 阶段工具调用更准
python main.py --provider deepseek --dir . --prompt "列出项目所有 .py 文件并统计总行数"
# 关键观察点：
#   1. 日志里有 [思考→规划] 提取到 ... 行
#   2. Action 阶段正确调 list_dir / bash 等工具（不再受 DSML 干扰）
#   3. 工具调用顺序与 thinking 规划一致
```

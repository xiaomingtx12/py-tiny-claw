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
       provider.generate(messages, [])
       得到纯文本 thinking trace
       追加为 assistant message
  -> Phase 2: Action
       provider.generate(messages, available_tools)
       得到最终文本或 tool calls
  -> 如果没有 tool calls：结束
  -> 如果有 tool calls：执行工具并追加 observation
  -> 下一轮
```

## Python 模块映射

| ref_docs 概念 | Python 模块 | 说明 |
| --- | --- | --- |
| `EnableThinking` | `AgentEngine.enable_thinking` | 是否启用慢思考阶段 |
| Thinking Phase | `tiny_claw.thinking.ThinkingStage` | 封装无工具推理调用 |
| Action Phase | `AgentEngine.run()` | 恢复工具列表后的行动阶段 |
| Mock Provider 区分阶段 | `provider/mock.py` | `available_tools` 为空时返回思考文本 |

## 设计决策

### 独立 `thinking` 包

把 Thinking 单独拆包（`src/tiny_claw/thinking/stage.py`），便于后续扩展自省、审查、压缩和 Plan Mode：

```text
src/tiny_claw/thinking/
├── __init__.py
└── stage.py
```

`AgentEngine` 只负责调度，`ThinkingStage` 负责执行无工具推理。

### Thinking Trace 是否进入上下文

把 Thinking 输出作为 `assistant` 消息追加进上下文。这样 Action 阶段能"看到自己刚才的计划"，再发起工具调用。如果后续需要隐藏或压缩 Thinking Trace，可以在 Context Compaction 或 Reporter 层处理。

### 是否默认开启

默认开启 Thinking。CLI 提供 `--no-thinking` 参数关闭。

## MockProvider 行为

`available_tools` 为空时，说明当前是 Thinking 阶段：

- 返回纯文本规划
- 不返回 tool calls

`available_tools` 非空时，说明当前是 Action 阶段：

- 根据用户任务或观察结果返回工具调用或最终答案

## 验证方式

```bash
python main.py
python main.py --prompt "读取 README.md" --dir .
PYTHONPATH=src python -m pytest
```

预期日志中能看到：

```text
[引擎] 第 1 轮：Thinking 阶段，暂时移除工具
[思考] ...
[引擎] 第 1 轮：Action 阶段，恢复工具
```

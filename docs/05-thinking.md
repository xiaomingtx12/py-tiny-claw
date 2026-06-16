# 03 Thinking 慢思考阶段

本文对应 `ref_docs` 第 03 章：在 ReAct 循环中剥离独立的 Thinking 阶段。

## 章节目标

基础 Agent Loop 会在每轮直接把工具列表交给模型，模型容易“看到工具就行动”，缺少规划。第 03 章的核心目标是把每轮循环拆成两个物理隔离的阶段：

1. **Thinking 阶段**：不提供任何工具 Schema，强制模型只能输出文本规划。
2. **Action 阶段**：重新提供工具 Schema，让模型基于刚才的规划发起工具调用或输出最终结果。

这就是 Two-Stage ReAct。

## Python 模块映射

| ref_docs 概念 | Python 模块 | 说明 |
| --- | --- | --- |
| `EnableThinking` | `AgentEngine.enable_thinking` | 是否启用慢思考阶段 |
| Thinking Phase | `tiny_claw.thinking.ThinkingStage` | 封装无工具推理调用 |
| Action Phase | `AgentEngine.run()` | 恢复工具列表后的行动阶段 |
| Mock Provider 区分阶段 | `provider/mock.py` | `available_tools` 为空时返回思考文本 |

## 执行流程

启用 Thinking 后，每轮循环为：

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

## 设计决策

### 为什么使用独立 `thinking` 包

虽然第 03 章的 Go 示例直接在 `engine/loop.go` 中实现 Thinking，但本项目后续会继续扩展自省、审查、压缩和 Plan Mode，因此 Python 版单独建立 `thinking` 包：

```text
src/tiny_claw/thinking/
├── __init__.py
└── stage.py
```

`AgentEngine` 只负责调度，`ThinkingStage` 负责执行无工具推理。

### Thinking Trace 是否进入上下文

当前阶段沿用教程方案：把 Thinking 输出作为 `assistant` 消息追加进上下文。这样 Action 阶段能“看到自己刚才的计划”，再发起工具调用。

后续如果要隐藏或压缩 Thinking Trace，可以在 Context Compaction 或 Reporter 层处理。

### 是否默认开启

为了体现第 03 章效果，本阶段默认开启 Thinking。CLI 后续可以增加参数关闭，例如 `--no-thinking`，但当前先保持最小实现。

## MockProvider 行为

`available_tools` 为空时，说明当前是 Thinking 阶段：

- 返回纯文本规划。
- 不返回 tool calls。

`available_tools` 非空时，说明当前是 Action 阶段：

- 根据用户任务或观察结果返回工具调用/最终答案。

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

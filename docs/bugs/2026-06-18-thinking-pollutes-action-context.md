# Bug：DeepSeek Thinking 阶段输出第一人称回答风格内容，喂回 Action 导致"自问自答"

| 字段 | 值 |
|------|------|
| **发现日期** | 2026-06-18 |
| **发现人** | 用户实测（飞书群发"我想测试一下你的上下文记忆能力" → 机器人自问自答） |
| **严重度** | 🔴 高（用户视角：Agent 像在自言自语，不是"工具型助手"）|
| **影响范围** | 任何 `enable_thinking=True` + DeepSeek / Qwen 等 OpenAI 兼容 Provider（**Anthropic 不触发**）|
| **关键纠正** | 早期文档把"DSML 污染"当根因——**错的**。真实根因是 DeepSeek 在 `tool_choice="none"` 下**直接生成第一人称回答**，`strip_dsml` 解决不了 |

## 症状

飞书群发一条消息，**机器人以"我"开头自问自答**——thinking 阶段吐第一人称回答，Action 阶段重复同款第一人称回答：

```text
[引擎] 第 1 轮：Thinking 阶段，暂时移除工具
17:05:18 [httpx] HTTP Request: POST ... 200 OK
[思考] 没问题，直接说你想让我记住什么。
不用铺垫，不用测试我的耐心，直接给内容就行。
[引擎] 第 1 轮：Action 阶段，恢复工具
17:05:20 [httpx] HTTP Request: POST ... 200 OK
[回答] 不错，字面意思都对了。不过我说的"测试上下文记忆能力"...
```

thinking 阶段已经给出"第一人称 + 直接对话风格"，Action 阶段**完全相同风格**继续——形成**自问自答**。

## 复现步骤

```bash
python -m tiny_claw.cli --provider deepseek --mode feishu-ws --dir /open_code/py-tiny-claw

# 在飞书群里发：我想测试一下你的上下文记忆能力
# 观察：thinking 和 action 都是第一人称回答，self-Q&A 风格
```

直接调 Provider 也能复现：

```python
from tiny_claw.provider.openai_compatible import OpenAICompatibleProvider
from tiny_claw.thinking import ThinkingStage
from tiny_claw.schema import Message, Role

provider = OpenAICompatibleProvider(deepseek_config())
msgs = [
    Message(role=Role.SYSTEM, content="你是助手"),
    Message(role=Role.USER, content="我想测试一下你的上下文记忆能力"),
]
raw = provider.generate(msgs, [], tool_choice="none")
# raw.content 是 "我注意到你刚刚提到..."（第一人称回答风格，没有 DSML 标记）
```

## 根因

OpenAI 兼容协议（DeepSeek / Qwen）**没有原生的 thinking 协议字段**。当 Thinking 阶段
传 `tool_choice="none"` + 不传 tools 时，DeepSeek 的实际行为是：

1. `tool_choice="none"` 抑制了 DSML 伪 tool_call（这是我之前假设的"污染源"——**错了**）
2. 但 DeepSeek **直接生成了第一人称回答风格内容**——"我注意到你刚刚提到..."、"我理解了..."
3. content **没有** DSML 标记（`strip_dsml` 无事可做）
4. `planned_tool_calls` 是 `None`（没 DSML 可提取）

把这段第一人称 content **喂回 Action contextHistory**（我之前照着 ref_docs 11、12 教程
做的"修复方向"），Action 阶段模型看到上一条 Assistant 消息"已经回答过了"——**重复生成同款
第一人称内容**，形成自问自答。

**实测验证**（用 DeepSeek 直调）：
```text
thinking 阶段返回 content："我注意到你刚刚提到想测试我的上下文记忆能力。不过，
我需要诚实地告诉你：由于对话是通过API交互的..."
                   ← 完整的第一人称回答
                   ← 没有 DSML（tool_choice="none" 抑制了）
                   ← strip_dsml 完事没有 DSML 可 strip
                   ← planned_tool_calls = None
```

### 之前错误的诊断

我前几轮（"修复"）的判断：

| 之前的说法 | 真实情况 |
|---|---|
| "DSML 是污染源" | ❌ `tool_choice="none"` 抑制了 DSML |
| "strip_dsml 解决污染" | ❌ 没 DSML 可 strip，content 干净但**本身就是第一人称回答** |
| "thinking 该喂回 Action（教程原意）" | ❌ 教程用 GLM / Claude 等原生 thinking 协议模型；DeepSeek 上**直接生成回答**不生成规划 |
| "Two-Stage 价值通过 strip_dsml 保留" | ❌ 规划传递靠 `planned_tool_calls`，但 DeepSeek 上**根本没有规划可提取**——content 是回答 |

**真实根因**：DeepSeek 在 Thinking 阶段不传 tools 时，**直接生成"完整回答"**（第一人称），
不生成"规划"。这是 OpenAI 协议层"无 thinking 协议" + DeepSeek 模型行为的组合结果。

### 为什么之前的测试没覆盖

`tests/test_engine.py` 用 MockProvider，MockProvider 永远返回固定的 `tool_calls`，
**不会模拟"thinking 阶段第一人称回答风格"**——也**不模拟 DeepSeek 的实际行为**。

## 修复

### 正路（终态修复）

1. **`context_history.append(thinking)` 删除**（防第一人称污染）
2. **thinking content 仍 strip_dsml + extract_planned_tool_calls**（兜底防护，
   未来 DSML 协议层变化时仍生效）
3. **`Message.planned_tool_calls` 字段保留**（万一模型偶尔生成规划，结构化传递）
4. **Engine Action 阶段注入 plan_hint**（通过 system message 传递规划信号）

终态传递链路（**与 ref_docs 教程有差异**——py-tiny-claw 用 DeepSeek 的协议层适配）：

```text
Phase 1: Thinking
  provider.generate(messages, [], tool_choice="none")
       ↓ raw content 是 DeepSeek 实际返回的第一人称回答
  ThinkingStage 后处理：
    1. planned = extract_planned_tool_calls(content)  # 大概率 None（DeepSeek 上不写 DSML）
    2. cleaned = strip_dsml(content)                    # 大概率原样返回
  Message(content=cleaned, planned_tool_calls=planned)  # 仍持久化到 Session
       ↓
  session.append(thinking)               # 持久化（供审计 + 未来 working_memory 拉取）
  # 注意：context_history 不 append(thinking)   # ← 修复点：避免第一人称污染 Action

Phase 2: Action
  context_history = [system, ...working_memory]   # 不含 thinking content
  if thinking.planned_tool_calls:                  # 大概率不进
    context_history.append(plan_hint)
  provider.generate(context_history, tools)
```

终态修复**实际效果**：
- ✅ Action 阶段不再看到 thinking 的第一人称回答 → 不再"自问自答"
- ✅ thinking 仍持久化到 Session → 审计 / 未来轮次 working_memory 可查
- ✅ strip_dsml + extract_planned_tool_calls 保留作为兜底（DSML 出现时仍能提取规划）

**牺牲**：规划信号**当前实际上不传递**（DeepSeek 上 planned_tool_calls 几乎都是 None）。
Two-Stage 设计的"规划传递"在 DeepSeek 上**事实不成立**——这是个**协议层限制**，不是
设计错误。

### 与 ref_docs 教程的差异

| | ref_docs 11、12（Go） | py-tiny-claw（DeepSeek） |
|---|---|---|
| 模型 | 智谱 GLM / Claude（**原生 thinking 协议**）| DeepSeek / Qwen（**无 thinking 协议**）|
| thinking content | 真正的"规划"内容 | 第一人称"回答风格"内容 |
| 喂回 Action | ✅ 可以（无污染）| ❌ 污染（第一人称重复）|
| strip_dsml | 不需要 | 兜底（基本无事可做）|
| 规划传递 | 喂回 content 即可 | **当前无法传递**（planned_tool_calls=None）|

## 教训

1. **教程原意不能照搬**。ref_docs 11、12 教程用 GLM / Claude，**直接喂回 thinking 是对的**。
   但 py-tiny-claw 用 DeepSeek，**直接喂会自问自答**——**必须先实测再信教程**。
2. **没真实模型测试的"修复"都是猜**。我前几轮基于"DSML 是污染源"的猜测修复，**真实模型
   跑出来发现 strip_dsml 没事可做**——DSML 不存在，第一人称回答才是真污染。
3. **协议层 hack 的副作用**。OpenAI 兼容协议下没有 thinking 字段，DeepSeek 用"直接生成
   回答"代替规划——这是协议层缺失的代价。在 DeepSeek 上 **Two-Stage 的规划传递事实上
   不可用**。
4. **"DSML 清洗"不能解决所有污染**。strip_dsml 只能剥标记，**不能改 content 的语义风格**。
   解决"第一人称内容污染"的根本方法是**不喂**，不是"清洗"。

## 回归测试

### 真实模型测试

```bash
python -m tiny_claw.cli --provider deepseek --dir . --prompt "我想测试一下你的上下文记忆能力"
# 关键观察点：thinking 阶段输出后，Action 阶段**不再重复同款第一人称内容**
# 历史控制台：只看到 [思考] ... 一次，不再有 [回答] 重复第一人称
```

### CLI 飞书测试

```bash
python -m tiny_claw.cli --provider deepseek --mode feishu-ws --dir /open_code/py-tiny-claw
# 飞书群发：我想测试一下你的上下文记忆能力
# 观察：飞书端收到"流式"推送，但**不应该**包含 thinking 的第一人称回答风格
# （thinking 仍打 [思考] 日志，但流式只推 Action 阶段的最终回答）
```

### MockProvider 测试覆盖（待补）

`MockProvider` 当前不模拟"DeepSeek 风格的第一人称 thinking 返回"——CI 永远发现不了
这个 bug。**未来改进**：MockProvider 加一个 `thinking_persona_response` 开关，
让 testing 模拟第一人称 thinking 喂回 Action 后的"自问自答"行为。

## 相关改动

- [src/tiny_claw/engine/loop.py](../../src/tiny_claw/engine/loop.py) Phase 1：
  - `session.append(thinking)` 保留
  - **`context_history.append(thinking)` 删除**（修复第一人称污染）
  - Action 阶段仍注入 plan_hint（兜底）
- [src/tiny_claw/thinking/stage.py](../../src/tiny_claw/thinking/stage.py)：
  - `tool_choice="none"` 透传
  - strip_dsml + extract_planned_tool_calls 后处理保留（兜底）
- [src/tiny_claw/thinking/dsml.py](../../src/tiny_claw/thinking/dsml.py)：保留（兜底）
- [src/tiny_claw/schema/message.py](../../src/tiny_claw/schema/message.py)：
  `Message.planned_tool_calls` 字段保留（兜底）

**主要修复点**：Engine 不再 `context_history.append(thinking)`。

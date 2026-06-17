# 16｜Context Compaction：阶梯降级式上下文压缩

## 问题

引入 Session + Working Memory 之后，引擎能通过"只截取最近 N 条消息"控制常规对话的 Token 消耗。但 Working Memory 只限制了"消息条数"，无法保护单条消息过于庞大的情况：

- Agent 调用 `read_file` 读取一个 1MB 的长日志（≈10w Token）
- 即使 Working Memory 只保护最近 3 条消息，这 1MB 的 `ToolResult` 仍会把整次 API 请求的载荷撑爆
- LLM Provider 直接返回 `400 context length exceeded`，整个 Engine 崩溃

工作记忆（条数限制）属于"业务级节流"，治不了"单次大文件暴击"的物理级 OOM。一旦物理极限被突破，所有业务逻辑都得让位给防溢出。

## 解决方案

新增 `Compactor`（上下文压缩器），在每次调用 `Provider.generate` 之前对 `context_history` 做一次阶梯降级：

| 区域 | 处理策略 | 触发条件 |
|------|---------|---------|
| System Prompt | 完全保留 | role == SYSTEM，无条件保留 |
| 远期 ToolResult | 全量掩码（替换为占位说明） | 不在 Working Memory 中、且 content 长度 > 200 字符 |
| 远期 Assistant 文本 | 折叠为占位 | 不在 Working Memory 中、且 content 长度 > 200 字符 |
| 短期 ToolResult | Head-Tail 截断 | 在 Working Memory 中、且 content 长度 > 1000 字符（保留前 500 + 后 500） |
| 任何 ToolCall | 永远不修改 | ToolCall 是逻辑链的证据 |

关键设计：

1. **用字符数估算"内存压力"**。精准 Token 计数需要 `tiktoken` 等 BPE 词表；对于 1MB 级别的暴击，是否 5000 还是 5300 Token 无关紧要，关键是不要让 10w Token 进入请求。1 字符 ≈ 1/4 Token（英文）/ 1/1.5 Token（中文），把阈值适当收紧即可。
2. **双重降级策略**：远期掩码释放物理空间（丢弃冗余数据），短期掐头去尾保住近期关键信息（错误开头 + 堆栈总结）。两者结合，丢弃冗余数据但死死保住意图和逻辑链。
3. **Compactor 是无状态工具，不写入 Session**。`Session._history` 中始终保存全量真实数据，方便人类翻阅回溯。`Compactor.compact()` 只在每轮送进 Provider 之前生成一份"压缩后视图"，原始数据完全不变。
4. **绝不修改 ToolCall 字段**。包括 Assistant 消息上的 `tool_calls` 和 User 消息上的 `tool_call_id`，这是维系 ReAct 逻辑链的关键。如果只删 ToolResult 不删对应 ToolCall，大模型会陷入"以为命令没发出去"的死循环。

## 模块映射

```
src/tiny_claw/
├── context/
│   ├── composer.py         # System Prompt 组装
│   ├── skill.py            # Skill 渐进式加载
│   └── compactor.py        # 【新增】Context Compaction（阶梯降级）
└── engine/
    └── loop.py             # 【修改】在 Thinking/Action 阶段前调用 compactor.compact()
```

## 关键接口

```python
# src/tiny_claw/context/compactor.py

class Compactor:
    def __init__(
        self,
        max_chars: int = 8000,
        retain_last_msgs: int = 6,
    ) -> None: ...

    def estimate_length(self, msgs: Sequence[Message]) -> int: ...

    def compact(self, msgs: Sequence[Message]) -> list[Message]: ...
```

`compact` 行为契约：

- 输入：完整的 `context_history`（含 system + working memory）
- 输出：一组新的 `Message` 列表，结构与输入同构（条数不变），内容按上面的"双重降级策略"处理
- 不原地修改任何输入消息（内部使用 `deepcopy`）

边界处理：

- `max_chars <= 0`：视为未配置，直接返回 `list(msgs)` 副本
- `retain_last_msgs <= 0`：把所有非 system 消息当作远期
- `compact` 永远不修改 `ToolCall` 字段（包括 Assistant 消息上的 tool_calls 和 User 上的 tool_call_id）
- 任何被压缩过的消息，会用 `"...[原始长度: N 字节]..."` 这样的占位文案，让模型感知到"曾经有过这段内容"但不要尝试引用细节

## 实现步骤

1. 新增 `src/tiny_claw/context/compactor.py`，实现 `Compactor` 类
2. 在 `context/__init__.py` 中导出 `Compactor`
3. 修改 `engine/loop.py`：
   - `AgentEngine.__init__` 增加可选 `compactor` 参数
   - `run_once` 中，在调用 `thinking_stage.run()` 与 `provider.generate()` 之前，对 `context_history` 调用 `compactor.compact()`，得到 `protected_context`
   - Thinking/Action 阶段全部使用 `protected_context`
   - Session 写入仍然使用全量响应（thinking/response/observation）
4. `cli.py` 不动（保留默认不压缩；测试/真实模型用户可显式注入）

## 验证方式

### 1. 单元测试（MockProvider，必跑）

在 `tests/test_context_compactor.py` 中覆盖：

| 测试 | 验证内容 |
|------|---------|
| `test_compactor_below_threshold_passthrough` | 总字符数低于水位线时，输出与输入完全一致 |
| `test_compactor_masks_old_tool_result` | 远期的 ToolResult 被掩码为占位文案 |
| `test_compactor_preserves_old_tool_call_intent` | 远期 Assistant 的 ToolCall 不被修改 |
| `test_compactor_folds_old_assistant_text` | 远期 Assistant 冗长文本被折叠 |
| `test_compactor_head_tail_truncates_recent_tool_result` | 短期保护区内的超长 ToolResult 走掐头去尾 |
| `test_compactor_protects_system_prompt` | System Prompt 永不被修改 |
| `test_compactor_estimate_length_includes_tool_calls` | 长度估算包含 tool_calls 的 name + arguments |
| `test_engine_with_compactor_truncates_protected_recent_tool_result` | Engine + Compactor 协作：第二道防线触发 |
| `test_engine_with_compactor_masks_old_tool_result_in_working_memory` | Engine + Compactor 协作：第一道防线触发 |
| `test_engine_without_compactor_is_unchanged` | 不传 compactor 时，Provider 收到的 content 等于 Session 中存储的 content |

### 2. 真实模型测试（可选）

```bash
# 真实模型（不强制）：构造一个超长 read_file 任务，验证不再 400 报错
PYTHONPATH=src python main.py --provider openai-compatible --prompt "读取 README.md" --dir .
```

不强制要求每次都跑真实模型。当用户配置了 API Key 且想验证 OOM 场景时，可以手动构造大文件复现——目标是让 Engine 在第 N 轮读取大文件后仍能继续推理而不报 `400 context length exceeded`。

## 局限性与演进方向

- **掐头去尾可能丢失关键堆栈**：如果超长文件中间的某个位置恰好是核心 Bug 堆栈，会被裁掉。生产环境可以考虑结合 `regex` 锚定（如保留"Traceback"前后若干行）。
- **远期掩码抹掉了执行结果**：保留 ToolCall 意图但丢了返回值。20 轮之后模型如果需要回顾早先的配置项，只能重发 `read_file`。业界常见的进阶做法是引入 LLM-based Summarization（异步调用轻量模型生成剧情提要）或 Memory Paging（向量数据库分块检索），代价是引入外部依赖与延迟。
- **字符估算偏粗**：BPE 精确计数能更精细地贴近 Provider 限额，但需要 `tiktoken` 依赖。当前的字符阈值已经留出 4× 安全余量，对常见 1MB 暴击场景足够。

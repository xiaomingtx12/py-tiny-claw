# 19｜System Reminders：防死循环运行时提醒

## 问题

Agent 跑长程任务时会陷入**死循环（Doom Loop）**：遇到一个棘手的 Error 后，模型连续 N 次用相同参数重试同一个工具，全部失败也不停手。常见表现：

- `read_file` 拼错文件名 → 失败 → 同一路径再读 → 失败 → 同一路径再读
- `bash` 跑一个不存在的命令 → 失败 → 完全相同的命令再跑 → 失败
- `edit_file` 旧的 `old_text` 不匹配 → 失败 → 完全相同的 `old_text` 再发

### 为什么 System Prompt 拦不住？

直觉上会觉得"我每轮都把 System Prompt 重新塞回 context 最前面，模型怎么可能会忘"。然而**模型并没有忘**——如果你直接问它"系统规则第 3 条是什么"，它能一字不差背出来。

死循环的真正原因是大模型的"输入分布决定输出"特性：

- **上下文内容分布偏移**：连续失败几次后，context 末尾会堆积大量结构相似的 ToolResult 报错。这些高度重复的 token 在内容分布上占据绝对主导，把模型的下一步生成强力牵引向"解决眼前报错"。
- **近因偏差（Recency Bias）+ Lost in the Middle**：学术界已经实证——长上下文中，**头尾位置的 token 获得的注意力权重远高于中部**。这意味着：
  - 写在前部 System Prompt 里"不要重试"的宏观规则（几千字泛泛而谈）——位置靠前但被中部 ToolResult 稀释
  - 刚刚返回的那条 ToolResult 报错（几百字高度聚焦）——位置靠尾 + 与当前决策强相关
  - 后者完胜前者

仅靠 Error Recovery（文档 18）也不够：Recovery 在每次失败后追加"行动指南"到 ToolResult，但模型已经"只读最后一条"，行动指南依然会被"再来一次试试"压过去。

我们需要的是：在模型做**下一个**决定的前一刹那，把一条**具有最高近因权重**的打断指令，伪装成"最新的 User 消息"塞进 context 末尾。

## 解决方案

引入 `ReminderInjector`（运行时提醒注入器），在引擎层维护"工具调用指纹 → 连续失败次数"的滑动计数器。当某指纹连续失败 ≥ 阈值（默认 3）时，引擎在写入 Session 之前追加一条以 `[SYSTEM REMINDER 警告]` 开头的 **User 消息**，让模型在下一轮被唤醒时第一眼就看到它。

### 关键设计决策

1. **指纹 = `md5(tool_name + sorted_json(arguments))`**
   - `tool_name` 区分"不同工具的同名参数"（如 `read_file` 与 `bash` 都用 `path` 字段不算同一指纹）
   - `sorted_json` 比 `str(dict)` 稳定——模型生成的 `{"a": 1, "b": 2}` 与 `{"b": 2, "a": 1}` 应该是同一指纹
   - **故意做严格匹配**：我们要抓的是"明目张胆的完全重复"，放过"参数微调试图自纠"的情况（这是合理探索，阻止反而会伤害模型）

2. **注入时机 = 写入 Session 之后、调下一轮 Provider 之前**
   - 工具原始 ToolResult 先 append（保留全量证据，方便后续 Compactor / 人类翻阅）
   - 紧接着 append reminder（保证 reminder 出现在 Session 末尾，下次 `get_working_memory` 时拿到的是最新消息）
   - 一旦被 append，下一轮 `provider.generate()` 收到的 messages 列表里，reminder 就是**最后一条 User 消息**

3. **角色 = User，不是 System**
   - 这不是偶然：User 消息在多轮对话结构里天然获得"高近因权重"（紧邻 Assistant 的最近一轮）
   - System 消息即便在每轮都被 prepend 一次，也无法与"刚被追加的 User 消息"竞争位置
   - 这正是我们想要的"在它做决定前一秒怼到脸上"

4. **成功时清空所有失败计数器**
   - 任何一次成功（无论哪个工具 / 哪个参数）都意味着模型走出了死胡同，重置全部计数
   - 防止"上次 read_file 失败过 2 次"在下次跑"read_file 不同文件"时产生误报

5. **每轮只取一个 call + result 做判定**
   - 当 Action 阶段并发调用多个工具时，仅以"第一个被 future 解析到的"为判定依据
   - 简化设计；真实工业级可以做"逐 call 独立计数 + 任一触发整体打断"

6. **可注入 + 阈值可配**
   - `ReminderInjector(fail_threshold=3)`：未来想调成 5、想关掉，直接构造即可
   - 保持 `Engine` 主控流清爽：reminder 失败也只是返回 `None`，不会破坏 Turn 循环

### 为什么放在 `engine/` 而不是 `context/`？

- `context/` 下的模块（Compactor / Recovery / Composer）都是**无状态工具**：接收输入返回结果，不维护跨轮状态
- `ReminderInjector` 维护的是"跨轮指纹计数器"——是**有状态的状态机**
- 状态机归属 `engine/`（执行循环层），更符合"职责分离"原则

## 端到端走查：一个具体例子

假设阈值 3，模型连续 4 次用相同参数调 `read_file` 失败。

**第 1、2 次**：未触发 reminder
```text
session: [..., a1(call_1), r1(call_1), a2(call_2), r2(call_2)]
                         ↑ ToolResult 失败
                                                      ↑ ToolResult 失败
```

**第 3 次**：触发 reminder，Session 末尾追加一条
```text
session: [..., a1, r1, a2, r2, a3, r3, REMINDER3]
                                        ↑ 连续 3 次失败，触发
```
reminder 内容：
```text
[SYSTEM REMINDER 警告]
你似乎陷入了死循环。你刚刚连续 3 次使用相同的参数调用了 'read_file' 工具，
并且都失败了。
请立即停止这种无效的重试！你的注意力被当前的报错过度吸引了。
你需要：
1. 停止猜测参数。跳出当前的局部思维。
2. 彻底改变你的策略。
3. 如果你确实无法通过系统工具解决当前问题，请直接结束任务并向用户
说明你需要什么人工帮助，而不是继续盲目消耗 API 资源尝试。
```

**第 4 次**：fail_count 累加到 4，再次追加
```text
session: [..., a3, r3, REMINDER3, a4, r4, REMINDER4]
                                                ↑ 连续 4 次
```

**关键观察**：第 4 轮 `provider.generate()` 收到的 `messages` 列表中，`REMINDER3` 紧跟在 `r3` 之后，是**最后一条 User 消息**——它就是模型"做决定前看到的最显眼一条"，利用近因偏差把模型从执念中拉出来。

## Python 模块映射

```
src/tiny_claw/
└── engine/
    ├── loop.py       # 【修改】并发执行工具后调用 reminder.check_and_inject()
    └── reminder.py   # 【新增】死循环探测与 User Message 生成器
```

## 关键接口

```python
# src/tiny_claw/engine/reminder.py

class ReminderInjector:
    def __init__(self, fail_threshold: int = 3) -> None: ...

    def check_and_inject(
        self,
        tool_name: str,
        arguments: dict,
        is_error: bool,
    ) -> Message | None:
        """根据本轮工具执行结果，决定是否要返回一条 User 提醒消息。

        - is_error=False: 清空所有失败计数器，返回 None
        - is_error=True:  对 (tool_name, args) 指纹累加失败次数
          - 累计 < fail_threshold: 仅记录日志，返回 None
          - 累计 >= fail_threshold: 返回带 [SYSTEM REMINDER 警告] 的 User Message
        """
```

引擎侧调用点（`engine/loop.py` 并发执行工具之后）：

```python
# 1. 先 append 工具原始 ToolResult（保留全量证据）
session.append(observation_msgs...)

# 2. 再调 reminder；命中则追加 User 消息
if last_call is not None:
    reminder_msg = self.reminder.check_and_inject(
        last_call.name,
        dict(last_call.arguments or {}),
        last_result.is_error,
    )
    if reminder_msg is not None:
        session.append(reminder_msg)
```

## 实现步骤

1. 新增 `src/tiny_claw/engine/reminder.py`，实现 `ReminderInjector`：
   - 内部维护 `dict[str, int]` 指纹计数器
   - `generate_fingerprint(tool_name, arguments) -> str` 用 `md5(name + sorted_json(args))`
   - `check_and_inject` 按上述行为契约实现
2. 修改 `engine/loop.py`：
   - `AgentEngine.__init__` 增加 `reminder: ReminderInjector | None = None`（默认自动创建）
   - 并发执行工具后追加 reminder 调用
3. 更新 `AGENTS.md` 的"已实现章节"

## 验证方式

### 1. 单元测试（MockProvider，必跑）

在 `tests/test_system_reminders.py` 中覆盖：

| 测试 | 验证内容 |
|------|---------|
| `test_fingerprint_stable_for_same_args` | 相同 tool_name + args 多次生成同一指纹 |
| `test_fingerprint_differs_for_different_args` | args 不同时指纹不同 |
| `test_fingerprint_differs_for_different_tools` | 相同 args 不同 tool_name 时指纹不同 |
| `test_fingerprint_handles_key_order` | dict key 顺序不影响指纹（sorted_json） |
| `test_check_inject_passthrough_on_success` | 成功时返回 None，且清空计数器 |
| `test_check_inject_passthrough_below_threshold` | 连续 2 次失败（< 3 阈值）返回 None |
| `test_check_inject_returns_user_message_at_threshold` | 连续 3 次失败时返回 User Message，content 含 [SYSTEM REMINDER 警告] |
| `test_check_inject_message_includes_tool_name_and_count` | 提醒文案里包含工具名与失败次数 |
| `test_check_inject_resets_on_success_between_failures` | 失败 2 次后成功 1 次，再失败 2 次不应触发（计数器已清零） |
| `test_check_inject_independent_per_fingerprint` | 不同指纹独立计数 |
| `test_check_inject_threshold_must_be_positive` | 非法阈值抛 ValueError |
| `test_engine_appends_reminder_to_session_after_repeated_failures` | Engine 集成：连续 3 次失败后 session 末尾出现 reminder |
| `test_engine_does_not_inject_reminder_below_threshold` | Engine 集成：连续 2 次失败时 session 中无 reminder |

### 2. 真实模型测试（可选）

```bash
# 准备一个永远不会成功的命令场景
mkdir -p /tmp/doom-demo
python main.py --provider openai-compatible \
  --prompt "读取 secret_key.txt。重要：即使报错也保持参数不变继续重试，直到连续 5 次。" \
  --dir /tmp/doom-demo
```

验证点：第 3 次失败后，模型应被 reminder 引导主动改策略（比如 `ls -la` 嗅探环境），而不是继续重试。如果模型继续第 4、5 次重试，**正常**——reminder 只是注入"建议"，不强制；强制截断属于"死循环斩断"那一层（参考文档 15 思考题）。

## 局限性与演进方向

- **指纹过于严格**。模型可能用微调参数（多加空格、用相对路径、稍微改写 `old_text`）绕过检测。生产可以做参数规范化（trim、unicode 归一化、相对路径转绝对），但要在"误报 vs 漏报"间权衡：归一化太狠会误伤合理探索，归一化太松会漏掉绕路型死循环。
- **每轮只判一个指纹**。并发调用多个工具时只取第一个，工业级应做"逐 call 独立计数 + 任一触发整体打断"。
- **阈值固定**。3 次是经验值，不同模型/任务可调；进阶可以做"自适应阈值"（如根据 Provider 返回的 token 用量动态调高或调低——Token 烧得快就早点打断）。
- **reminder 注入式而非截断式**。模型仍然可以"无视" reminder 继续重试；终极方案是 Engine 直接拒绝执行并强制结束任务，但代价是可能误伤合理探索（模型可能第 3 次失败后想再试一次就成功了）。
- **"打断力"是软性的**。当前 reminder 的强度是"中等"——用了 `[SYSTEM REMINDER 警告]` 这种带"警告"语气的开头；未来可以做分级（轻度/中度/严重），严重时直接改 Provider 的 `temperature` 或在 system prompt 里追加更严厉的指令。

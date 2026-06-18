# 23｜飞书流式输出与卡片审批：Reporter/HumanChannel 的飞书增强

## 问题

py-tiny-claw 已经接入了飞书 Webhook / WebSocket 两种入站模式，模型回答用
`FeishuReporter.on_message()` 一条条发到群里。落地到真实协作场景后还剩两块硬伤：

1. **模型长回答只能"等最终落地"**。当前 `on_message` 在 Engine 整段回答生成完毕才
   调一次 `lark.im.v1.message.create()`。模型跑十几秒时，群里的同事只看到一片沉默，
   体验跟 CLI 模式有断崖式落差。需要流式：边生成边把已写出的部分推到飞书卡片上。
2. **审批走文本命令 `approve <taskID>`**。`StdinHumanChannel` 风格是 CLI 友好；
   飞书群协作时同事得记命令、记 taskID，没人愿意用。`ref_feishu/lark-samples-main/
   card_interaction_bot/python/main.py` 示范了**交互卡片按钮**模式：
   点 "Approve" / "Reject" 按钮直接触发 `P2CardActionTrigger` 回调，这才是企业 IM
   该有的姿势。

## 解决方案

两块各自独立、各自复用现有抽象：

- **流式输出** —— `FeishuReporter` 改造 `on_message()`：
  - 不再单条 `message.create()` 推送整段回答。
  - 改为先 `create()` 一条占位消息（"⏳ 正在生成..."），拿到 `message_id`；
  - 启动一个内部 `StreamingBuffer`，每次 `on_message` 拿到增量文本就追加缓冲；
  - 启动后台 flush 协程 / 线程，每 `flush_interval` 秒（默认 1.5s）把当前缓冲内容
    `PATCH`（`message.update`）到占位消息上，**更新的是同一个 message_id**；
  - `finish()` 时强制 flush 一次，把完整文本写回占位消息，停止后台线程。

- **卡片审批** —— 新增 `FeishuHumanChannel`：
  - 复用现有 `HumanChannel` 抽象（`send_approval_request` + `wait_for_approval_input`）。
  - `send_approval_request` 调 `im.v1.message.create()` 发一张 interactive 卡片：标题
    "⚠️ 需要审批"、字段含 tool_name / arguments / task_id、底部两个按钮
    "Approve" / "Reject"，按钮的 `action.value.action` 区分动作。
  - `FeishuBot` 的事件分发器额外 `register_p2_card_action_trigger()` 回调，回调里
    调 `ApprovalManager.resolve()`，附 reason "用户在飞书卡片点击 Approve"。
  - `wait_for_approval_input` 在卡片模式下只是个占位（实际阻塞由
    `ApprovalManager.wait_for_approval` 的 Event 承担，跟 `StdinHumanChannel` 同构）。

### 流式方案选型理由

| 候选 | 取舍 |
| --- | --- |
| **Provider 层 delta 流**（每 token 回调）| 跨 provider 改造大；Engine `run_once` 同步结构得改；非当前阶段目标 |
| **Message 级节流**（最终回答到来后**模拟**流式）| 真正贴合 "模型长回答场景"，无 Provider 协议改动；落地点就是 `FeishuReporter.on_message()` |
| 不流式 | 体验差，问题未解 |

选 Message 级：把"流"伪装在"等整段回答到达后"做 PATCH 推进。本质上是"让用户尽早看到
  完整答案"——模型在 Engine 层跑完前，Repoter 拿到的是一个完整 content 字符串，
  所以"流"其实是**对已生成文本的渐进展示**（按句子切分推进）。

## Python 模块映射

```
src/tiny_claw/
├── reporter/
│   ├── base.py                       (保持纯净，不动)
│   ├── terminal.py                   (保持纯净，不动)
│   ├── feishu_reporter.py            (【改造】新增 StreamingFeishuReporter)
│   └── feishu_streaming.py           (【新增】StreamingBuffer：占位消息 + 节流 PATCH)
└── human_in_the_loop/
    ├── human_channel.py              (保持纯净，StdinHumanChannel 不动)
    └── feishu_human_channel.py       (【新增】FeishuHumanChannel：交互卡片实现)
```

CLI `FeishuReporter` 的**单次推送**行为保持不变（向后兼容），新增的
`StreamingFeishuReporter` 通过 `FeishuBot` 默认装配进来。

## 关键接口

### 流式 Reporter

```python
# src/tiny_claw/reporter/feishu_reporter.py

class StreamingFeishuReporter(FeishuReporter):
    """飞书流式 Reporter：on_message 触发占位消息 + 后台 PATCH 推进。

    行为契约：
    - on_message(content) 第一次调用 → 创建占位消息，缓存 content + 启动 flush 线程
    - on_message(content) 后续调用 → 追加到缓冲
    - finish() → 强制 flush 一次完整内容，停止后台线程
    - 整个生命周期：占位消息**只创建一次**，所有 PATCH 都改这一条 message_id
    """

    def __init__(
        self,
        client: lark.Client,
        chat_id: str,
        flush_interval: float = 1.5,
    ) -> None:
        super().__init__(client, chat_id)
        self._flush_interval = flush_interval
        self._placeholder_id: str | None = None
        self._buffer: list[str] = []
        self._buffer_lock = threading.Lock()
        self._flush_thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._placeholder_text = "⏳ 正在生成..."

    def on_message(self, content: str) -> None:
        # 1. 第一次调用：创建占位消息（同步阻塞，确保 message_id 就绪）
        if self._placeholder_id is None:
            self._placeholder_id = self._create_placeholder()
            if self._placeholder_id is None:
                # 创建失败就退化成单次推送（兜底）
                super().on_message(content)
                return
            self._start_flush_thread()

        # 2. 追加缓冲
        with self._buffer_lock:
            self._buffer.append(content)

    def finish(self) -> None:
        """强制 flush + 停止后台线程。Engine 在 ReAct 整轮结束时调一次。"""
        self._stop_event.set()
        if self._flush_thread is not None:
            self._flush_thread.join(timeout=2.0)
        # 最后一次强制同步 PATCH（保证占位消息内容是最终完整版）
        self._flush_now()

    def _create_placeholder(self) -> str | None:
        # 用普通 text 消息（msg_type=text）作为占位
        # 后面 PATCH 也用 UpdateMessageRequest 改 content
        ...

    def _start_flush_thread(self) -> None:
        if self._flush_thread is not None:
            return
        t = threading.Thread(target=self._flush_loop, daemon=True, name="feishu-streaming-flush")
        self._flush_thread = t
        t.start()

    def _flush_loop(self) -> None:
        while not self._stop_event.is_set():
            self._stop_event.wait(self._flush_interval)
            if self._stop_event.is_set():
                break
            self._flush_now()

    def _flush_now(self) -> None:
        with self._buffer_lock:
            if not self._buffer:
                return
            # 拼接所有累计片段
            content = "".join(self._buffer)
        self._update_message(self._placeholder_id, content)

    def _update_message(self, message_id: str, text: str) -> None:
        # 用 lark_oapi 的 UpdateMessageRequest / message.update(content-only)
        # 如果 SDK 没暴露，fallback 为删除原消息 + 重发（不优雅但能跑）
        ...
```

### 卡片审批 Channel

```python
# src/tiny_claw/human_in_the_loop/feishu_human_channel.py

class FeishuHumanChannel(HumanChannel):
    """飞书人类通道：发交互卡片 + 注册 P2CardActionTrigger 回调 resolve。

    行为契约：
    - send_approval_request 调 im.v1.message.create 发 interactive 卡片（含两个按钮）
    - wait_for_approval_input 实际不被调用（ApprovalManager 走 Event.wait）
    - 卡片按钮点击由 FeishuBot 的 _on_card_action 监听 + 调 GlobalApprovalMgr.resolve()
    """

    def __init__(self, client: lark.Client, chat_id: str) -> None:
        self._client = client
        self._chat_id = chat_id

    def send_approval_request(
        self, task_id: str, tool_name: str, arguments: dict[str, Any]
    ) -> None:
        card = _build_approval_card(task_id, tool_name, arguments)
        content = json.dumps(card, ensure_ascii=False)
        req = (
            CreateMessageRequest.builder()
            .receive_id_type("chat_id")
            .request_body(
                CreateMessageRequestBody.builder()
                .receive_id(self._chat_id)
                .msg_type("interactive")
                .content(content)
                .build()
            )
            .build()
        )
        try:
            self._client.im.v1.message.create(req)
        except Exception:
            logger.exception("飞书审批卡片发送失败")

    def wait_for_approval_input(self, task_id: str) -> tuple[bool, str]:
        # 实际阻塞由 ApprovalManager 的 Event.wait 承担
        # 卡片按钮点击 → FeishuBot._on_card_action → resolve()
        return True, "feishu card: 审批由 ApprovalManager 协调"


def _build_approval_card(task_id: str, tool_name: str, arguments: dict) -> dict:
    """构造一张交互卡片：标题 + 工具信息 + Approve / Reject 按钮。

    按钮 action.value 携带 task_id 和 action 名称，card_action_trigger 回调
    拿到 value 后分发到 ApprovalManager.resolve。
    """
    return {
        "config": {"wide_screen_mode": True},
        "header": {
            "title": {"tag": "plain_text", "content": "⚠️ 需要审批"},
            "template": "orange",
        },
        "elements": [
            {
                "tag": "div",
                "fields": [
                    {"is_short": True, "text": {"tag": "lark_md", "content": f"**任务 ID**\n`{task_id}`"}},
                    {"is_short": True, "text": {"tag": "lark_md", "content": f"**工具**\n`{tool_name}`"}},
                ],
            },
            {
                "tag": "div",
                "text": {
                    "tag": "lark_md",
                    "content": f"**参数**\n```json\n{json.dumps(arguments, ensure_ascii=False, indent=2)}\n```",
                },
            },
            {
                "tag": "action",
                "actions": [
                    {
                        "tag": "button",
                        "text": {"tag": "plain_text", "content": "✅ Approve"},
                        "type": "primary",
                        "value": {"action": "approve", "task_id": task_id},
                    },
                    {
                        "tag": "button",
                        "text": {"tag": "plain_text", "content": "❌ Reject"},
                        "type": "danger",
                        "value": {"action": "reject", "task_id": task_id},
                    },
                ],
            },
        ],
    }
```

### FeishuBot 卡片回调桥接

```python
# src/tiny_claw/reporter/feishu_bot.py（节选新增方法）

def _build_handler(self, verify_token, encrypt_key) -> lark.EventDispatcherHandler:
    return (
        lark.EventDispatcherHandler.builder(verify_token, encrypt_key)
        .register_p2_im_message_receive_v1(self._on_message)
        .register_p2_card_action_trigger(self._on_card_action)  # 新增
        .build()
    )

def _on_card_action(self, data) -> None:
    """卡片按钮点击回调：分发到 ApprovalManager.resolve()."""
    from lark_oapi.event.callback.model.p2_card_action_trigger import P2CardActionTrigger
    action = data.event.action
    value = action.value or {}
    action_name = value.get("action")
    task_id = value.get("task_id")
    if not action_name or not task_id:
        return

    if action_name == "approve":
        from tiny_claw.human_in_the_loop import GlobalApprovalMgr
        GlobalApprovalMgr.resolve(task_id, True, "飞书卡片审批通过")
    elif action_name == "reject":
        from tiny_claw.human_in_the_loop import GlobalApprovalMgr
        GlobalApprovalMgr.resolve(task_id, False, "飞书卡片审批被拒")
```

### 装配点

`FeishuBot` 在创建 `FeishuReporter` 时改为 `StreamingFeishuReporter`，并在入站
消息里把 `FeishuHumanChannel` 注入 `set_current_human_channel()`：

```python
# src/tiny_claw/reporter/feishu_bot.py

def _on_message(self, data):
    ...
    client = _build_lark_client()
    reporter = StreamingFeishuReporter(client, chat_id)

    # 注入飞书人类通道（只对本 chat 生效）
    from tiny_claw.human_in_the_loop import set_current_human_channel
    set_current_human_channel(FeishuHumanChannel(client, chat_id))
    ...
```

`FeishuBot._run_loop` 在 `engine.run_once` 完成后调一次
`reporter.finish()` 触发最后一次 flush。

## 行为契约 / 边界

1. **流式 Reporter 必须 `finish()`**。否则后台线程一直跑、缓冲不刷完，占位消息停在
   "⏳ 正在生成..."。`FeishuBot._run_loop` 在 `engine.run_once` 结束（异常路径也
   算）后用 `try/finally` 保证 `reporter.finish()` 被调。
2. **占位消息创建失败** → 退化到父类 `FeishuReporter.on_message` 行为（单条推送整段
   文本）。流式降级为非流式。
3. **PATCH 失败**（限流 / 网络） → 静默写日志，不抛异常。下次 `flush_interval` 再试。
4. **多轮 ReAct 下的流式**。当前 Engine 在同一轮内只调一次 `on_message`（最终回答），
   但如果未来改成"每 step 调一次 on_message"，同一 `StreamingFeishuReporter` 实例
   的"追加到缓冲"逻辑天然兼容——占位消息一直 PATCH 同一条，缓冲不断累加。
5. **审批卡片只看自己群**。`FeishuHumanChannel` 持有 `chat_id`；卡片只发到对应群，
   按钮点击回调也只处理这个群的 taskID（跨群 ID 不会冲突，因为 taskID 是模型生成
   的全局唯一 ID）。后续要做"跨群隔离"也容易。
6. **审批卡片按钮的 `action.value` 必须带 `task_id`**。这是 `ApprovalManager`
   唯一能定位"唤醒哪个 Event"的字段。
7. **不破坏 CLI 模式**。`StreamingFeishuReporter` 只在 `feishu` / `feishu-ws` 模式
   用到，CLI 模式继续用 `TerminalReporter` + `StdinHumanChannel`。

## 演进方向

- **真流式（Provider delta）**：未来 Provider 层暴露 `stream_generate()` 时，
  `StreamingFeishuReporter` 改持有一个 `on_token(delta)` 接口；占位消息 PATCH
  频率可以激进到 200ms。当前 Message 级流式是"为不改动 Provider 协议"做的妥协。
- **审批卡片支持备注**：复刻 `card_interaction_bot/python/main.py` 里
  `notes_input` form_value 的模式——Reject 时让用户填理由，reason 直接带在
  `ApprovalManager.resolve(task_id, False, notes)` 里。
- **审批历史归档**：当前 `ApprovalManager._pending` 审批完就 pop，事后查不到。
  可在 `resolve()` 里写一条审计日志（tool_name / arguments / 决策人 / 时间），
  走 `AuditMiddleware` 同款套路。
- **审批卡片 To-Do 列表**：用户一次发来多个待审批 ToolCall，群里贴出"3 张审批卡
  片"而不是"3 条独立消息"，通过 `BatchSendMessage` 一次性发出。

## 验证方式

### 1. 单元测试（MockProvider，必跑）

在 `tests/test_feishu_streaming.py` 中覆盖：

| 测试 | 验证内容 |
| --- | --- |
| `test_streaming_reporter_creates_placeholder_once` | 第一次 `on_message` 创建占位消息，后续只 PATCH 不创建 |
| `test_streaming_reporter_appends_to_buffer` | 多次 `on_message` 拼接为完整文本（顺序、空白保留）|
| `test_streaming_reporter_finish_flushes_full_content` | `finish()` 强制 flush，缓冲清空 |
| `test_streaming_reporter_placeholder_creation_failure_falls_back` | create 占位消息失败时退化为单次推送（不发流式）|
| `test_streaming_reporter_flush_interval_patches_periodically` | 用 mock clock，1.5s 间隔触发 PATCH |

在 `tests/test_feishu_human_channel.py` 中覆盖：

| 测试 | 验证内容 |
| --- | --- |
| `test_feishu_human_channel_sends_approval_card` | 卡片 JSON 结构正确：title / 字段 / Approve+Reject 按钮 / value.task_id |
| `test_feishu_human_channel_card_action_approve_resolves` | P2CardActionTrigger 回调 value.action=approve → `GlobalApprovalMgr.resolve(True)` |
| `test_feishu_human_channel_card_action_reject_resolves` | P2CardActionTrigger 回调 value.action=reject → `GlobalApprovalMgr.resolve(False)` |
| `test_feishu_human_channel_card_action_unknown_value_no_op` | 未知 action / 缺 task_id 时不抛异常也不 resolve |

测试用 `unittest.mock` 替换 lark Client 的 `im.v1.message.create` /
`im.v1.message.update` / `event_handler.do`，不依赖真实 lark SDK 调用。

### 2. CLI Smoke Test（MockProvider）

```bash
# 流式 reporter 跑一轮（不会真发飞书消息，因为 chat_id 不可达就 fallback）
# 这一步主要看 Engine 主循环 + reporter.finish() 的兜底逻辑
python main.py --provider mock --prompt "列一下 README.md 头 3 行" --dir .

# 真实模型（千问）跑同样的 prompt，确认 reporter 没有破坏 CLI 输出
python main.py --provider qwen --prompt "列一下 README.md 头 3 行" --dir .
```

**关键观察点**：
- 终端输出与改造前一致（CLI 模式不受影响）
- 没有 `RuntimeError: 飞书消息发送失败` 之类异常
- mock 模式下 Engine 跑完一轮不卡住（说明 `reporter.finish()` 正常触发）

### 3. 真实飞书测试（手动）

需要环境变量 `FEISHU_APP_ID` / `FEISHU_APP_SECRET`，且开发者后台配好 `im:message`
+ `im:message.group_at_msg` 等权限。

```bash
# WebSocket 长连接模式（推荐，本地无需公网 IP）
python main.py --mode feishu-ws --provider qwen --dir .

# 在飞书群给机器人发："写一首七言绝句"
# 观察：
#   1. 机器人先回一条 "⏳ 正在生成..."
#   2. 1~2 秒后该消息内容被 PATCH 为 "江上..."（已写出的部分）
#   3. 再过 1~2 秒被 PATCH 为完整版七言绝句
# 关键观察点：消息条数 = 1（只创建一次占位），不是 3~4 条刷屏
```

审批卡片测试：
```bash
# 同一个机器人进程，发："把 README.md 第一行删掉"
# 观察：
#   1. 机器人发一条 interactive 卡片，含 Approve / Reject 按钮
#   2. 点 ✅ Approve → 卡片消失（被 PATCH 为"已批准"）→ Agent 继续往下跑
#   3. 再发一条 "rm -rf /tmp/test-x" 试试
#      → 又一张审批卡 → 点 ❌ Reject → 卡片消失（被 PATCH 为"已拒绝"）→ Agent 收
#        到"人类拒绝：飞书卡片审批被拒"的 ToolResult
# 关键观察点：点完按钮到 Agent 后续行为的时间差 < 1s
```

## 参考资料

- `ref_feishu/lark-samples-main/card_interaction_bot/python/main.py`：
  `P2CardActionTrigger` 回调 + `interactive` 卡片 + `UpdateMessageRequest` 改卡片内容。
- `ref_feishu/lark-samples-main/robot_quick_start/python/`：env 变量 + Webhook 模式。
- 飞书 OpenAPI：
  - 发送消息 `POST /im/v1/messages`（`lark.im.v1.message.create`）
  - 更新消息 `PUT /im/v1/messages/{message_id}`（`lark.im.v1.message.update`）
  - 卡片回调 `card.action.trigger`（`P2CardActionTrigger`）

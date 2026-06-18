# Bug：StreamingFeishuReporter 全程静默无日志，无法区分"流式失败"和"流式没跑"

| 字段 | 值 |
|------|------|
| **发现日期** | 2026-06-18 |
| **发现人** | 用户实测（飞书群里没收到流式消息，但控制台没任何提示） |
| **严重度** | 🟡 中（不影响功能，但排查飞书端问题时控制台像"完全没跑"） |
| **影响范围** | `StreamingFeishuReporter` 的所有正常路径 |

## 症状

飞书群发消息后，控制台只看到 Engine 的 `[思考] / [引擎] 第 N 轮` 等 print，**完全看不到飞书这边的"占位消息已创建 / PATCH 已发送"日志**。

排查时无法区分：
1. 占位消息创建失败 → fallback 到一次性推送（流式功能没生效）
2. 占位消息创建成功，但后台 PATCH 线程崩了（流式卡在第一版）
3. 占位消息 + PATCH 全部正常，但用户飞书端没刷新

## 复现步骤

```bash
python -m tiny_claw.cli --provider deepseek --mode feishu-ws --dir /tmp/safe-demo

# 飞书群里发消息：列一下当前目录
# 观察控制台：Engine 主循环 print 都齐，但飞书 Reporter 那边 0 输出
```

## 根因

[src/tiny_claw/reporter/feishu_reporter.py](src/tiny_claw/reporter/feishu_reporter.py) 旧版 `StreamingFeishuReporter`：

```python
def _create_placeholder(self) -> str | None:
    ...
    response = self._client.im.v1.message.create(req)
    if not response.success():
        logger.warning(...)    # 只有失败时才 logger
    message_id = getattr(response.data, "message_id", None)
    return message_id         # ← 成功路径完全静默


def _update_message(self, message_id, text) -> None:
    ...
    if not response.success():
        logger.warning(...)
    # ← 成功路径完全静默
```

`_flush_now()` 也只调 `_update_message`，不打印结果。`finish()` 也不打。

正常路径下（占位 + 多次 PATCH + finish）一行 print 都没有，**只有失败才 logger.warning**。

## 修复

[src/tiny_claw/reporter/feishu_reporter.py](src/tiny_claw/reporter/feishu_reporter.py) 三处加 print：

```python
# 1. 占位消息创建成功
print(f"[流式] 占位消息已创建 chat_id={self._chat_id} message_id={message_id}")

# 2. PATCH 成功（在 _flush_now 里）
ok = self._update_message(self._placeholder_id, content)
if ok:
    print(
        f"[流式] PATCH message_id={self._placeholder_id} "
        f"长度={len(content)} 内容预览={content[:40]!r}"
    )

# 3. finish 完成
print(f"[流式] finish() 完成 message_id={self._placeholder_id}")
```

`_update_message` 返回 `bool` 让 `_flush_now` 能判断 PATCH 是否真的成功。

### 设计决策：print vs logger

选 `print` 而不是 `logger.info`：
- Engine 主循环本来就用 `print`（如 `[思考] / [回答] / [引擎] 第 N 轮`），保持一致
- 飞书流式是"演示性"日志，开发者调时希望直接看到，print 比 logger 更显眼

## 教训

- **正常路径也要打日志**。失败警告 + 正常静默是常见的 anti-pattern，排查问题时等于"成功和失败看起来一样"。
- **后台线程的任务更要有可见日志**——主线程被 Engine print 占满，后台 flush 线程完全没人知道它在干嘛。

## 回归测试

无需新单测（print 不影响行为）。手工验证：

```bash
python -m tiny_claw.cli --provider deepseek --mode feishu-ws --dir /tmp/safe-demo
# 飞书群发消息 → 控制台应出现：
# [流式] 占位消息已创建 chat_id=... message_id=om_xxx
# [流式] PATCH message_id=om_xxx 长度=N 内容预览='...'
# [流式] finish() 完成 message_id=om_xxx
```

## 相关改动

- [src/tiny_claw/reporter/feishu_reporter.py](src/tiny_claw/reporter/feishu_reporter.py)：
  - `_create_placeholder`：占位成功 print
  - `_flush_now`：PATCH 成功 print，`_update_message` 返回 `bool`
  - `finish`：完成 print
# Bug：get_working_memory 孤儿 ToolResult 检测只看 Role.USER，长会话触发 400 死循环

| 字段 | 值 |
|------|------|
| **发现日期** | 2026-06-18 |
| **发现人** | 用户实测（飞书群发 `find` 类返回超长 stdout，Engine 在第 11-13 轮反复 400） |
| **严重度** | 🔴 高（用户视角的"Agent 卡死"，且会**反复 POST 直到历史窗口滑动才恢复**） |
| **影响范围** | 任何 `Session._history` 长度 > `working_memory_limit`（默认 6）的场景；多轮 ReAct / 长工具输出尤其容易触发 |
| **相关 bug** | 直接派生自 [2026-06-17-tool-message-role.md](2026-06-17-tool-message-role.md)：那次修复改了 `ToolResult.role` 但**没同步更新** working_memory 的孤儿检测 |

## 症状

飞书群发消息触发多轮 ReAct 后，第 N 轮开始 **Thinking 阶段连续 400**：

```text
[引擎] 第 11 轮：Thinking 阶段，暂时移除工具
15:28:31 [tiny_claw.reporter.feishu_reporter] 模型正在慢思考...
15:28:31 [httpx] HTTP Request: POST https://api.deepseek.com/chat/completions "HTTP/1.1 400 Bad Request"
[引擎] 第 11 轮：Thinking 阶段异常 BadRequestError: Error code: 400 - {'error': {'message': "Messages with role 'tool' must be a response to a preceding message with 'tool_calls'", 'type': 'invalid_request_error'}}
[引擎] 第 12 轮：开始推理
15:28:32 [httpx] HTTP Request: POST https://api.deepseek.com/chat/completions "HTTP/1.1 400 Bad Request"
[引擎] 第 12 轮：Thinking 阶段异常 BadRequestError 400
[引擎] 第 13 轮：开始推理
15:28:32 [httpx] HTTP Request: POST https://api.deepseek.com/chat/completions "HTTP/1.1 400 Bad Request"
[引擎] 第 13 轮：Thinking 阶段异常 BadRequestError 400
[引擎] 第 14 轮：开始推理
15:28:32 [httpx] HTTP Request: POST https://api.deepseek.com/chat/completions "HTTP/1.1 200 OK"   ← 突然恢复
```

报错信息 `Messages with role 'tool' must be a response to a preceding message with 'tool_calls'`：DeepSeek 协议要求 `role=tool` 必须紧跟 `assistant(tool_calls)` 消息，**连续多个 tool result 不允许**（OpenAI 协议要求 assistant→tool→assistant→tool 严格交替）。

## 复现步骤

```bash
# 启动机器人（任何 OpenAI 兼容 Provider 都触发）
python -m tiny_claw.cli --provider deepseek --mode feishu-ws --dir /path/to/large/repo

# 在飞书群里发：列出所有 .py 文件
# 模型会调 find / list_dir，返回 N 条结果，触发 N 轮 ReAct
# 第 6 轮以后（取决于 working_memory_limit）：出现 400 死循环
```

CLI 模式也能复现：

```bash
python -c "
from tiny_claw.session import Session
from tiny_claw.schema import Message, Role, ToolCall
sess = Session(session_id='orphan', work_dir=__import__('pathlib').Path('.'))
for i in range(10):
    sess.append(Message(role=Role.USER, content=f'old {i}'))
sess.append(Message(role=Role.ASSISTANT, content='', tool_calls=[ToolCall(id='c', name='bash', arguments={})]))
for i in range(5):
    sess.append(Message(role=Role.TOOL, content=f'r{i}', tool_call_id='c'))
mem = sess.get_working_memory(limit=5)
print([m.role for m in mem])   # 期望：空 或 全是 user/assistant
# 实际：[<Role.TOOL: 'tool'>, <Role.TOOL: 'tool'>, ...] ← bug：孤儿 TOOL 没剥
"
```

## 根因

[src/tiny_claw/session/session.py](src/tiny_claw/session/session.py) 旧版 `get_working_memory` 孤儿检测：

```python
while len(result) > 0:
    first = result[0]
    if first.role == Role.USER and first.tool_call_id is not None:   # ← 只看 Role.USER
        result = result[1:]
    else:
        break
```

这段代码是 [2026-06-17-tool-message-role bug 修复前](2026-06-17-tool-message-role.md) 写的——当时 `ToolResult.role == Role.USER`，所以"role 是 USER 且带 tool_call_id" = 孤儿检测。

修复 2026-06-17 的协议 bug 时，把 `tools/registry.py` 里 `Message(role=Role.USER, ...)` 改成 `Message(role=Role.TOOL, ...)`，**但 `get_working_memory` 的孤儿检测没同步更新**——它仍然只检测 `Role.USER`，`Role.TOOL` 的孤儿 ToolResult **完全漏检**。

### 死循环的精确路径

1. Session 历史长度 20+（跑了多轮 `find`）
2. `get_working_memory(limit=6)` 取最后 6 条
3. 最后 6 条：`[assistant(tool_calls), tool, tool, tool, tool, tool]`（5 个连续 tool result）
4. **截断边界恰好是 `Role.TOOL` 消息**，孤儿检测不识别它（只看 `Role.USER`）
5. Provider 收到 `[assistant(tool_calls), tool×5]` → DeepSeek 报 400
6. Engine catch 异常 → append `[系统告警] Thinking 阶段失败...` SYSTEM 消息 → `continue`
7. 下一轮再调，又拿到**同样**的最后 6 条 → 又 400 → 又 continue
8. **死循环**，每轮都发一次 POST + 收到 400，直到工作记忆窗口滑动、`assistant(tool_calls)` 重新进入窗口才恢复（用户日志里第 14 轮才 OK）

## 修复

[src/tiny_claw/session/session.py](src/tiny_claw/session/session.py) 孤儿检测覆盖 `Role.TOOL`（修复后标准 role）+ `Role.USER`（兼容老 Session 持久化数据）：

```python
while len(result) > 0:
    first = result[0]
    # 孤儿工具响应：角色是 USER 或 TOOL 且带 tool_call_id。
    # 兼容 Role.USER 是因为老的 Session 持久化数据可能用旧 role；新代码
    # 全部用 Role.TOOL（见 2026-06-17-tool-message-role bug 修复）。
    if first.tool_call_id is not None and first.role in (Role.USER, Role.TOOL):
        result = result[1:]
    else:
        break
```

要点：
- **`tool_call_id` 判断移到 `role` 之前**：让两种 role 的检测逻辑统一
- **`Role.USER` 保留**：兼容从老版本 Session 持久化文件加载的历史（如果未来支持磁盘持久化）

## 教训

- **改 schema 时要全局搜引用**。`ToolResult.role` 字段从 `USER` 改成 `TOOL` 时，至少 3 处代码（registry / provider / session）需要同步——这次漏了 session 的孤儿检测，触发了 8 月后又一轮的死循环 bug。
- **测试覆盖要包含"协议角色枚举"**。MockProvider 不校验 `Role.TOOL` 是否真的符合 OpenAI 协议，所以这个 bug **只能在真实模型测试里发现**。
- **死循环类 bug 的特征**：每次循环做相同事、产生相同结果、加相同 system 消息。日志特征是 `连续 N 轮相同错误 + 突然恢复`。看到这种模式立刻怀疑"上下文窗口边界问题"。

## 回归测试

[tests/test_feishu_streaming.py](../../tests/test_feishu_streaming.py) 新增 2 个测试：

```python
def test_get_working_memory_drops_orphan_tool_result_with_role_tool() -> None:
    """截断边界恰好是 role=TOOL 的 ToolResult 时，必须丢弃。"""

def test_get_working_memory_drops_orphan_tool_result_with_role_user() -> None:
    """兼容老数据：role=USER + tool_call_id 也算孤儿。"""
```

未来真实模型测试要加一条：

```bash
# 触发 find / grep 返回大量结果，让 Session 历史 > working_memory_limit
python -m tiny_claw.cli --provider deepseek --dir . \
  --prompt "用 find 列出所有 .py 文件"
# 关键观察点：循环到第 6 轮以后不能出现连续 400 死循环
```

## 相关改动

- [src/tiny_claw/session/session.py](src/tiny_claw/session/session.py) `get_working_memory`：孤儿检测覆盖 `Role.USER + Role.TOOL`
- [tests/test_feishu_streaming.py](../../tests/test_feishu_streaming.py)：2 个新测试
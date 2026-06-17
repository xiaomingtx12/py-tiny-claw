# Bug：Provider 层缺失 RoleUser+ToolCallID → role=tool 的协议翻译

| 字段 | 值 |
|------|------|
| **发现日期** | 2026-06-17 |
| **发现人** | 用户实测（DeepSeek 400）+ Claude 排查 + 用户核对 ref_docs |
| **严重度** | 🔴 高（在严格 Provider 上直接 400 拒绝服务）|
| **影响范围** | 所有 OpenAI 兼容 Provider（openai-compatible / qwen / minimax / deepseek）|
| **首次出错 Provider** | DeepSeek（api.deepseek.com）|

## 症状

用 --provider deepseek 跑带 Middleware 审批的 Agent，拒绝后第 2 轮 Provider 抛：

    openai.BadRequestError: Error code: 400 - {"error": {
      "message": "An assistant message with tool_calls must be followed by
                  tool messages responding to each tool_call_id.
                  (insufficient tool messages following tool_calls message)",
      ...
    }}

关键观察：
- --provider openai-compatible（智谱）/ --provider qwen / --provider minimax 跑同样的指令**不报错**——它们宽松校验
- DeepSeek 严格按 OpenAI 协议校验 → 直接 400

## 复现步骤

    python main.py --provider deepseek --prompt "在当前目录创建 requirements.txt" --dir /tmp/perm-test
    # 拒绝后 → DeepSeek 400 → 进程崩

## 根因

py-tiny-claw 当前的 OpenAI Provider（src/tiny_claw/provider/openai_compatible.py）转换时**漏写了 Role.USER + tool_call_id → OpenAI role=tool 的翻译**：

    if message.role == Role.USER:
        api_messages.append({"role": "user", "content": message.content})  # ← bug：tool_call_id 直接丢掉
        continue

Engine 把 tool result 装进 Role.USER + tool_call_id 后，Provider 直接把 tool_call_id 丢翻译成 role: user 透传给 OpenAI API。**只有 DeepSeek 这种严格 Provider 会校验协议并返回 400**——智谱/千问/minimax 都宽松校验所以表面看起来 work。

**为什么 bug 藏得这么久**：12 个测试用 MockProvider，不做协议校验；真模型测试都跑宽松 Provider。

## 设计选择：保持 ref_docs 还是改用 RoleTool？

ref_docs 04 的 Schema 实际只用了 3 种 role（system / user / assistant），通过 Provider 翻译把 RoleUser + tool_call_id 翻译成 OpenAI 的 role=tool：

    // ref_docs 04 OpenAIProvider
    case schema.RoleUser:
        if msg.ToolCallID != "" {
            openaiMsgs = append(openaiMsgs, openai.ToolMessage(msg.Content, msg.ToolCallID))
        } else {
            openaiMsgs = append(openaiMsgs, openai.UserMessage(msg.Content))
        }

**py-tiny-claw 选择了另一条路**（项目负责人决定）：

- **Schema 层直接用 RoleTool**（不区分 user 输入 vs tool result）—— Engine 写 role=Role.TOOL 表达 tool result
- **Provider 层一对一翻译** —— OpenAI RoleTool → OpenAI role=tool；Anthropic RoleTool → user message + tool_result block

**为什么这个选择也合理**（虽然跟 ref_docs 04 不一致）：
- 内部语义更清晰（role 一眼能看出是 tool result）
- Provider 转换逻辑更简单（每种 role 一对一映射）
- 对单 Provider / 简单项目更友好

**代价**：
- Anthropic Provider 的 RoleTool 分支**不**翻译成 user message（ref_docs 写法）——直接发 role=tool，Anthropic SDK 可能会拒
- 跨 Provider 项目未来接入 Anthropic 时要单独写"RoleTool → user+block"的分支


## 修复

**正确分层**（与 ref_docs 04 一致）：

1. **Schema 层保持 Role.USER**（src/tiny_claw/engine/loop.py:188）：

    results[idx] = Message(
        role=Role.USER,  # 协议转换交给 Provider 层（参考 ref_docs 04 OpenAIProvider 写法）
        content=final_output,
        tool_call_id=result.tool_call_id,
    )

2. **Provider 层做翻译**（src/tiny_claw/provider/openai_compatible.py:50-65）：

    if message.role == Role.USER:
        # 与 ref_docs/04 OpenAIProvider 保持一致：Role.USER + tool_call_id
        # 时翻译成 OpenAI 协议的 role=tool 消息（DeepSeek / 严格 Provider 必填）
        if message.tool_call_id:
            api_messages.append({
                "role": "tool",
                "tool_call_id": message.tool_call_id,
                "content": message.content,
            })
        else:
            api_messages.append({"role": "user", "content": message.content})
        continue

## 修正记录

最初以为 bug 在 Engine 层（Role.TOOL vs Role.USER），把 schema 层改成 Role.TOOL —— **这是错的方向**。**用户核对 ref_docs 后**才意识到：ref_docs 全部用 RoleUser（包括 ref_docs/02, 03, 04, 09），正确做法是保持 Schema 层 RoleUser，**让 Provider 转换**。

已回滚 Engine 的 Role.TOOL 改动，**保留**正确的 Provider 转换修复。

教训：port 跨语言教程时，**Provider 转换层是最容易漏的**——它不是"业务逻辑"，是"协议适配"，ref_docs 用 switch case 显式列了出来，我们 port 时容易"看 schema 写 schema"，忽略 switch case 里的翻译逻辑。

## 教训

1. **跨语言 port 时要逐行看转换层**。Schema 数据结构和 Provider 转换代码**是两个独立的设计层**——前者统一抽象，后者适配协议。只看 schema 会漏掉转换。
2. **commit message 不可信**。"对齐 Go 版"听起来像改善，**但 ref_docs 里 Go 的 RoleUser 写法本身正确**——是因为我们 Provider 漏翻译才出问题。
3. **宽松 Provider 会隐藏协议 bug**。智谱/千问/minimax 都宽松校验，**DeepSeek 一跑就暴露**——这就是"用真模型 + 严格 Provider 测试"的价值。

## 回归测试

    def test_provider_translates_role_user_with_tool_call_id_to_role_tool():
        """回归测试：Provider 必须把 Role.USER + tool_call_id 翻译成 OpenAI role=tool。"""
        from tiny_claw.provider.openai_compatible import _to_openai_messages
        msgs = [
            Message(role=Role.ASSISTANT, content="",
                    tool_calls=[ToolCall(id="c1", name="x", arguments={})]),
            Message(role=Role.USER, content="result", tool_call_id="c1"),
        ]
        api = _to_openai_messages(msgs)
        # 找 tool_call_id=c1 的消息
        tool_msg = next(m for m in api if m.get("tool_call_id") == "c1")
        assert tool_msg["role"] == "tool"  # 不是 "user"
        assert tool_msg["content"] == "result"

## 相关 bug

- 2026-06-17-engine-no-exception-handler.md —— **同一个崩溃现象**的另一个层面：本 bug 是协议层（消息格式错），那个是异常处理层（崩了不恢复）。两个 bug 修完才真"安全"。
- 早期修复版本（本文件前一版）错误地把根因归在 Engine 层的 Role.TOOL vs Role.USER——**这是误判**。正确归类是 Provider 层的协议翻译缺失。本文件已重写。

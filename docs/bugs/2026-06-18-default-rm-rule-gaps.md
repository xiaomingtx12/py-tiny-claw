# Bug：默认 `rm` 规则只覆盖 `rm -rf`，普通 `rm 文件` 静默放行

| 字段 | 值 |
|------|------|
| **发现日期** | 2026-06-18 |
| **发现人** | 用户实测（飞书发"删除 b.txt"，b.txt 被直接删除，没弹审批卡片） |
| **严重度** | 🔴 高（破坏"防御纵深"的核心承诺——YOLO 模式下用户以为有审批，实际没拦住） |
| **影响范围** | 所有 `rm <file>` 命令；DeepSeek / Qwen / OpenAI 等所有 Provider |
| **相关 bug** | [2026-06-17-permissions-pattern-anchor.md](2026-06-17-permissions-pattern-anchor.md) 同属"规则漏匹配"类别 |

## 症状

用户在飞书群里说"删除 b.txt"，**模型真的调 `bash rm b.txt` 把文件删了，控制台和飞书端都没弹审批卡片**。

```text
[引擎] 第 1 轮：并发执行 1 个工具调用
15:13:12 [tiny_claw.reporter.feishu_reporter] 工具调用: bash, 参数={'command': 'rm b.txt'}
15:13:12 [tiny_claw.reporter.feishu_reporter] 工具结果 (bash): 命令执行成功，无终端输出。
[引擎] 第 2 轮：开始推理
...（模型确认删除成功）
[回答] 好的，`b.txt` 文件已成功删除。
```

期望行为：调 `rm` 之前**必须弹审批卡片**，让用户在卡片上点 ✅ / ❌。

## 复现步骤

```bash
# 启动机器人
python -m tiny_claw.cli --provider deepseek --mode feishu-ws --dir /tmp/safe-demo

# 准备一个待删文件
echo "important data" > /tmp/safe-demo/b.txt

# 在飞书群里发：删除 b.txt
# 观察：b.txt 被直接删除，飞书端没收到任何审批卡片
```

CLI 模式同理：

```bash
python -c "
from tiny_claw.human_in_the_loop import is_dangerous_command
print(is_dangerous_command('bash', {'command': 'rm b.txt'}))
# 期望输出：PermissionAction.ask
# 实际输出：PermissionAction.allow ← bug
"
```

## 根因

[src/tiny_claw/human_in_the_loop/permissions.py](src/tiny_claw/human_in_the_loop/permissions.py) 旧版 `DEFAULT_RULES` 只覆盖级联删除：

```python
Rule(
    tool="bash",
    action=DENY,
    pattern=r"rm\s+(-[a-z]*f[a-z]*\s+|.*-rf)",   # ← 只匹配 rm -f / rm -rf
    reason="级联删除不可逆，已被系统拒绝",
),
# ... DENY dd, fork bomb
# 然后直接跳到 ALLOW：没"任何 rm 都 ASK"这条规则
```

正则 `rm\s+(-[a-z]*f[a-z]*\s+|.*-rf)`：
- `rm -rf /tmp/x` ✓ 命中（DENY 直接拦截）
- `rm -f /tmp/y` ✓ 命中（DENY）
- `rm b.txt` ✗ 不命中（**没 -f 也没 -rf**，正则不匹配）
- 全部 rules 未命中 → fallback `(ALLOW, "")` → 静默放行

`rm b.txt` 在生产场景下一样危险（误删关键文件），但被规则集放过了。

## 修复

[src/tiny_claw/human_in_the_loop/permissions.py](src/tiny_claw/human_in_the_loop/permissions.py) 新增一条 ASK 规则，**位置必须在 DENY `rm -rf` 之后**：

```python
DEFAULT_RULES: tuple[Rule, ...] = (
    # 黑名单：明显破坏性
    Rule(
        tool="bash",
        action=DENY,
        pattern=r"rm\s+(-[a-z]*f[a-z]*\s+|.*-rf)",
        reason="级联删除不可逆，已被系统拒绝",
    ),
    Rule(tool="bash", action=DENY, pattern=r"\bdd\s+if=", reason="dd 写盘操作不可逆"),
    Rule(tool="bash", action=DENY, pattern=r":\(\)\s*\{", reason="Fork bomb：检测到危险的 shell 函数炸弹"),
    # 灰名单：需人工审批
    Rule(tool="bash", action=ASK, pattern=r"\brm\s+", reason="删除文件需要人类管理员批准"),  # ← 新增
    Rule(tool="bash", action=ASK, pattern=r"\bsudo\b", reason="提权操作需要人类管理员批准"),
    ...
)
```

### 规则顺序保证（关键）

| 命令 | 命中规则 | 最终结果 |
|---|---|---|
| `rm -rf /tmp/x` | DENY `rm\s+(-[a-z]*f[a-z]*\s+|.*-rf)`（在前）| DENY 直接拦截，**不发审批卡** |
| `rm b.txt` | ASK `\brm\s+`（在后）| ASK 弹卡片，用户点 ✅ 后才执行 |
| `ls -la` | 全不命中 | ALLOW 放行 |

`\brm\s+` 必须放在 DENY `rm -rf` 之后——否则 `rm -rf` 也会走 ASK（先匹配先返回），破坏"明显破坏性直接拦截"的语义。

### 已知遗留：DENY 不通知用户

`rm -rf /tmp/x` 被 DENY 直接拦截后，模型只看到 `执行被系统拦截：级联删除不可逆，已被系统拒绝`，**用户看不到任何提示**。如果要"DENY 也发卡片告知"，需要：
1. `MiddlewareDecision` 增加 `notify_user` 字段
2. MiddlewareChain 触发 DENY 后额外调 HumanChannel 发一条通知消息

这个改进独立成后续工作，本 bug 文档不展开。

## 教训

- **设计"防御规则"时不能只覆盖"最坏情况"**：`rm -rf` 是最坏情况，但 `rm config.yaml` / `rm .env` / `rm -i b.txt` 也是真实风险。**任何删除操作的不可逆性都成立**，规则应该按"操作类别"拦截，不是按"危险等级"逐条列举。
- **规则集要"宁滥勿缺"**：少一条规则 = 一次静默破坏。建议定期 audit 默认 rules，把"任何涉及删除 / 覆盖 / 不可逆副作用"的命令都进 ASK。

## 回归测试

新增 [tests/test_feishu_streaming.py](../../tests/test_feishu_streaming.py) 末尾 2 个测试：

```python
def test_default_rule_rm_plain_file_asks_approval() -> None:
    from tiny_claw.schema import ASK
    from tiny_claw.human_in_the_loop import is_dangerous_command
    assert is_dangerous_command("bash", {"command": "rm b.txt"}) == ASK
    assert is_dangerous_command("bash", {"command": "rm -i b.txt"}) == ASK


def test_default_rule_rm_rf_still_denied() -> None:
    from tiny_claw.schema import DENY
    from tiny_claw.human_in_the_loop import is_dangerous_command
    assert is_dangerous_command("bash", {"command": "rm -rf /tmp/x"}) == DENY
    assert is_dangerous_command("bash", {"command": "rm -f /tmp/y"}) == DENY
```

## 相关改动

- [src/tiny_claw/human_in_the_loop/permissions.py](src/tiny_claw/human_in_the_loop/permissions.py) `DEFAULT_RULES`：新增 `rm` ASK 规则
- [tests/test_feishu_streaming.py](../../tests/test_feishu_streaming.py)：2 个新测试
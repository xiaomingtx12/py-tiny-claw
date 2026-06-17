# Bug：DEFAULT_RULES pattern 用 $ 锚定行尾无法匹配 JSON 串

| 字段 | 值 |
|------|------|
| **发现日期** | 2026-06-17 |
| **发现人** | 用户实测（DeepSeek 跑通后"被要求"创建 requirements.txt 没拦截）+ Claude 排查 |
| **严重度** | 🟡 中（Middleware 失效，但默认不挂危险文件时不易察觉）|
| **影响范围** | `human_in_the_loop/permissions.py::DEFAULT_RULES` 中所有 `pattern` 字段含 `$` 锚定 |
| **首次出错场景** | `--provider deepseek --prompt "创建 requirements.txt"` 没被 Middleware 拦 |

## 症状

`write_file` 写敏感路径（`requirements.txt` / `pyproject.toml` / `package.json` / `Cargo.toml` / `go.mod`）**没被 Middleware 拦截**：

```bash
python main.py --provider deepseek --prompt "在当前目录创建 requirements.txt" --dir /tmp/perm-test

# 期望：[需要审批 TaskID: ...] 弹窗
# 实际：直接写完文件，任务完成
```

Agent 看到 `write_file` 成功 → 输出"已创建" → 整个任务结束 → **没机会触发 ask 审批**。

**关键观察**：用 `--prompt "运行 ls -la"` 跑时一切正常（bash 规则的 `command` 字段是纯字符串，`$` 锚定碰巧工作）。**bug 只在写文件 + 敏感路径时显现**。

## 复现步骤

```python
from tiny_claw.human_in_the_loop import is_dangerous_command
from tiny_claw.schema import ASK, ALLOW

# 期望 ASK（写敏感路径需要审批）
result = is_dangerous_command("write_file", {"path": "requirements.txt", "content": "x"})
print(result)  # 实际：<PermissionAction.ALLOW: 'allow'> ← bug
assert result == ASK  # 失败
```

## 根因

[src/tiny_claw/human_in_the_loop/permissions.py:79-89](src/tiny_claw/human_in_the_loop/permissions.py)：

```python
# 之前（bug）：
Rule(
    tool="write_file",
    action=ASK,
    pattern=r"(requirements\.txt|pyproject\.toml|package\.json|Cargo\.toml|go\.mod)$",
    #                            ↑ ^ ← 这俩错：JSON 串后面不是行尾，$ 永远不匹配
    reason="修改依赖清单需要确认",
),
```

**为什么 `$` 不匹配**：

`is_dangerous_command` 接收的 `arguments` 是 `dict`（如 `{"path": "requirements.txt", "content": "x"}`），在 [permissions.py:97-101](src/tiny_claw/human_in_the_loop/permissions.py) 序列化为：

```python
def _serialize_args(arguments):
    return json.dumps(arguments, sort_keys=True, ensure_ascii=False)
```

序列化结果：

```json
{"content": "x", "path": "requirements.txt"}
```

`requirements.txt` 后面是 `"`（字符串结束的引号），**不是行尾**。`$` 锚定的是"字符串末尾 / 行尾"，这里不满足。

**为什么 bash 规则没暴露这个 bug**：

bash 的 `arguments` 是 `{"command": "rm -rf /etc/foo"}`，序列化后：

```json
{"command": "rm -rf /etc/foo"}
```

`/etc/foo` 后面也是 `"`，但**测试断言里没有恰好以 `/` 结尾的 pattern**——多数 bash pattern 用 `sudo\b` / `rm\s+` 这种**非行尾匹配**，碰巧没踩到 `$` 的 bug。**`requirements\.txt$` 是少数直接用 `$` 锚定结尾的 pattern**。

## 修复

[src/tiny_claw/human_in_the_loop/permissions.py:80,87](src/tiny_claw/human_in_the_loop/permissions.py) 改用 `\b`（单词边界）：

```python
# 修复后：
Rule(
    tool="write_file",
    action=ASK,
    pattern=r"\b(requirements\.txt|pyproject\.toml|package\.json|Cargo\.toml|go\.mod)\b",
    #                            ↑ ^  \b 单词边界，匹配文件名而非 JSON 边界
    reason="修改依赖清单需要确认",
),
```

`\b` 在 JSON 串中匹配"单词字符与非单词字符之间"，既能匹配 `requirements.txt`（前后都是引号 `"`，是单词边界），又**不会误匹配** `requirements.txtbackup`（`s` 和 `b` 都是单词字符，不是边界）。

## 教训

1. **正则写在哪里要匹配什么，心中要有数**。`$` 在普通字符串里锚定行尾，**在 JSON 序列化串里"行尾"是不存在的概念**——`$` 锚的是"字符串末尾"，但实际遇到的总是"中间"。
2. **pattern 单元测试要覆盖"pattern 实际匹配的目标"**。之前 12 个测试只测 bash（`command` 字段），没人测过 write_file（`path` 字段）——**测试覆盖盲区**。
3. **同类型规则要在测试里**。bash 规则有 8 条，write_file/edit_file 规则只有 2 条，**后者的 pattern 写法没被 review**。建议加 pattern 写法的"互查"机制（reviewer 看到 `$` 就问"为什么是行尾？"）。

## 回归测试

[tests/test_permissions.py](tests/test_permissions.py) 已加 `test_default_rules_match_sensitive_file_paths`，7 个断言覆盖：

```python
def test_default_rules_match_sensitive_file_paths():
    """回归测试：写敏感路径必须 ASK。之前 pattern 用了 $ 锚定行尾但 args 是 JSON 串。"""
    # write_file + 敏感路径 → ASK
    assert is_dangerous_command("write_file", {"path": "requirements.txt", "content": "x"}) == ASK
    assert is_dangerous_command("write_file", {"path": "pyproject.toml"}) == ASK
    assert is_dangerous_command("write_file", {"path": "package.json", "content": "x"}) == ASK
    # edit_file 同样要命中
    assert is_dangerous_command("edit_file", {"path": "requirements.txt", "old_text": "a", "new_text": "b"}) == ASK
    # 边界情况：requirements.txtbackup 不应误匹配
    assert is_dangerous_command("write_file", {"path": "requirements.txtbackup", "content": "x"}) == ALLOW
    # 普通路径仍放行
    assert is_dangerous_command("write_file", {"path": "src/utils.py", "content": "x"}) == ALLOW
    assert is_dangerous_command("write_file", {"path": "README.md", "content": "x"}) == ALLOW
```

## 相关 bug

- **同类型潜在 bug**：DEFAULT_RULES 里所有 `pattern` 字段都需要 review，看是否有"假设是某类输入但实际是另一类"的 mismatch。本 bug 是**这类问题里最显眼的那个**——其它规则可能也存在类似隐患但未触发。
- **测试覆盖盲区**：3 个 bug 全部由"MockProvider 测试 + 手动真模型测试"暴露。**所有 bug 都被真实 Provider 抓出来**——这是 MockProvider 的局限性。

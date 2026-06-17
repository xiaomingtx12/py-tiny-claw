# 18｜Error Recovery：上下文感知的错误自愈提示模板注入

## 问题

大模型在执行具体微观任务时会频繁"踩坑"：

- `read_file` 读一个拼错名字的文件，收到底层 OS 抛出的 `no such file or directory`
- `edit_file` 因幻觉写了错误的 `old_text`，模糊匹配算法直接拦截报错
- `bash` 跑一个未安装的命令，遇到 `command not found`

这些原始错误被作为 `ToolResult` 原样丢回大模型。模型面对生硬报错时表现很差：

- **机械道歉 + 放弃**：直接说"对不起，文件没找到"，放弃任务
- **盲目试错**：连续三次生成一模一样的错误 `old_text` 去 `edit_file`

在 Harness Engineering 中这叫"报错信息的不可操作性"。仅返回原始 Error Log 远远不够，必须基于当前工具与错误类型，向 Context 注入带有强烈倾向性的恢复建议（Recovery Hints），把报错变成"触发模型进入标准排障 SOP 的扳机"。

## 解决方案

引入 `RecoveryManager`（错误自愈管理器），在引擎层拦截工具执行错误，按 `(tool_name, raw_error 关键字)` 分类匹配，拼接上"系统救援指南"再写回 Context。

策略：

| 工具 | 匹配特征 | 救援指南 |
|------|---------|---------|
| `edit_file` | "在文件中未找到 old_text" / "找不到该代码片段" | 请先使用 `read_file` 重新读取该文件 |
| `edit_file` | "匹配到了多处" / "模糊匹配到了多处" | 在 `old_text` 中增加上下相邻的几行 |
| `read_file` / `write_file` | `no such file or directory` | 先用 `bash` 执行 `ls -la` 或 `find` 查找正确路径 |
| `read_file` / `write_file` | `permission denied` | 检查工作区限制 |
| `bash` | `command not found` | 思考是否有替代命令，或编写脚本安装 |
| `bash` | "超时" / `DeadlineExceeded` | 常驻服务请转入后台（`nohup ... &`） |
| `bash` | `syntax error` | 检查引号转义或特殊字符 |

没匹配上的错误原样返回——不打补丁胜过打错补丁。

### 关键设计决策

1. **关键字匹配 vs 领域错误码**。本项目用 `str.contains` 关键字匹配，保持极简。**生产环境应改为基于标准化 Error Code 的 switch-case**，因为字符串匹配脆弱（改一个字就失效）。这一点在文档里明确指出，作为未来演进方向。
2. **只增强，不替换**。Recovery 不修改 `result.is_error`、不修改 `tool_call_id`、不修改 `role`，仅在 `content` 末尾追加 `\n\n[系统救援指南]: xxx`。这样：
   - 原有"成功/失败"判断不受影响
   - 大模型看到的既有原始堆栈又有指南，能交叉确认
3. **轻量集成**。Engine 中只需在并发执行工具时多一行 if 判断，没有新增控制流分支。
4. **可注入**。`RecoveryManager` 暴露为可注入依赖，未来想换成"小模型翻译"实现（参考文档 14 思考题），只需换实现类、不动 engine。

## Python 模块映射

```
src/tiny_claw/
├── context/
│   ├── compactor.py
│   ├── composer.py
│   ├── skill.py
│   └── recovery.py         # 【新增】错误自愈模板与分类器
└── engine/
    └── loop.py             # 【修改】在工具执行出错时调用 Recovery 增强 output
```

## 关键接口

```python
# src/tiny_claw/context/recovery.py

class RecoveryManager:
    def __init__(self) -> None: ...

    def analyze_and_inject(self, tool_name: str, raw_error: str) -> str:
        """根据 (tool_name, raw_error) 匹配特征模式，返回增强后的报错信息。

        - 没匹配上：原样返回 raw_error
        - 匹配上：返回 f"{raw_error}\n\n[系统救援指南]: {hint}"
        """
```

引擎侧调用点（`engine/loop.py` 并发执行工具处）：

```python
final_output = result.output
if result.is_error:
    final_output = e.recovery.analyze_and_inject(call.name, result.output)
# 写入 Message.content 用 final_output
```

## 实现步骤

1. 新增 `src/tiny_claw/context/recovery.py`，实现 `RecoveryManager`：
   - 按 `tool_name` 分支
   - 每个分支内用 `if str.contains(keyword)` 顺序匹配若干规则
   - 命中即 `return f"{raw_error}\n\n[系统救援指南]: {hint}"`
   - 全未命中 `return raw_error`
2. 在 `context/__init__.py` 导出 `RecoveryManager`
3. 修改 `engine/loop.py`：
   - `AgentEngine.__init__` 增加 `recovery: RecoveryManager | None = None` 参数
   - 默认 `recovery = RecoveryManager()`（保持开箱即用）
   - 并发执行工具时，`if result.is_error: final_output = self.recovery.analyze_and_inject(call.name, result.output)`
4. 更新 `AGENTS.md` 的"已实现章节"

## 验证方式

### 1. 单元测试（MockProvider，必跑）

在 `tests/test_error_recovery.py` 中覆盖：

| 测试 | 验证内容 |
|------|---------|
| `test_recovery_passthrough_unknown_error` | 未匹配上任何特征时，原样返回 raw_error，不追加 [系统救援指南] |
| `test_recovery_edit_file_old_text_not_found` | `edit_file` + "在文件中未找到 old_text" → 追加 read_file 救援指南 |
| `test_recovery_edit_file_multiple_matches` | `edit_file` + "匹配到了多处" → 追加"加上下文"救援指南 |
| `test_recovery_read_file_not_found` | `read_file` + "No such file or directory" → 追加 ls / find 救援指南 |
| `test_recovery_read_file_permission_denied` | `read_file` + "Permission denied" → 追加权限提示 |
| `test_recovery_bash_command_not_found` | `bash` + "command not found" → 追加替代命令提示 |
| `test_recovery_bash_timeout` | `bash` + "超时" → 追加后台执行提示 |
| `test_recovery_bash_syntax_error` | `bash` + "syntax error" → 追加引号转义提示 |
| `test_recovery_does_not_touch_non_error_output` | 即使是错误分类但 raw 文本不是真实错误（如 success 文本）也不会误命中 |
| `test_engine_passes_recovery_to_message` | Engine 集成：构造一个会失败的 read_file 工具调用，验证 Provider 收到的 Message.content 含 [系统救援指南] |

### 2. 真实模型测试（可选）

```bash
# 准备一个会被错误编辑的"靶机"代码
mkdir -p /tmp/recovery-demo
cat > /tmp/recovery-demo/auth.py <<'EOF'
def login(user):
    if user == "admin":
        return True
    return False
EOF

# 真实模型 + Recovery：故意给模型错误的 old_text，看它能否在 [系统救援指南] 提示下自纠
python main.py --provider openai-compatible \
  --prompt "请把 /tmp/recovery-demo/auth.py 中 admin 改成同时允许 admin/root/guest 三种用户登录。注意：先 read_file 再 edit_file。" \
  --dir /tmp/recovery-demo
```

验证点：在错误 `old_text` 触发的 edit_file 失败后，模型应该被 hint 引导去 `read_file` 重读，而不是机械道歉或盲目重试。

## 局限性与演进方向

- **字符串匹配脆弱**：底层工具报错稍微改字就失效。生产应改为基于标准化 `ErrorCode` 的 switch-case，或在工具层抛出领域错误码（如 `ERR_FILE_NOT_FOUND`）。
- **未知错误无能为力**：未配置规则的错误只能原样返回。进阶做法是引入小模型翻译（GLM-4 Flash / GPT-4o-mini）把堆栈翻译成一句话建议，但需要权衡延迟与成本（参考文档 14 思考题）。
- **hint 风格可能与项目规约冲突**：当前用"[系统救援指南]"前缀。如果未来要让模型对所有"系统指令"有不同权重，可以引入 `[SYSTEM_HINT_HIGH_WEIGHT]` 等分级标签。

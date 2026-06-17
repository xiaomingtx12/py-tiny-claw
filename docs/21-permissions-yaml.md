# 21｜Permissions：可配置 + 热加载的危险命令拦截规则

## 问题

`docs/20-middleware-approval.md` 引入的 Middleware + 人工审批解决了"高危命令物理拦截"问题，但它的规则表（`rm -rf`、`sudo`、`chmod 777` 等）被**硬编码在 Python 源码里**。生产场景下这会立刻暴露三个问题：

1. **改规则要重编 + 重启**。运维团队要求把 `kubectl delete` 也加进拦截名单，开发者必须改 `human_in_the_loop/permissions.py`、重新打包、重启 Agent——任何配置变更都不能"非侵入"。
2. **每个项目 / 环境的规则不同**。金融项目里 `drop database` 是 deny，但数据分析项目里 `drop` 是 ask；通用 hardcode 无法满足"项目级"或"环境级"差异。
3. **规则不透明**。安全审计、运维排查、新人 onboarding 时，规则藏在代码深处，没有一份独立可读的"安全策略说明书"。

硬编码是"不及格"的工业实践，应该用**外部配置文件 + 热加载**实现"动态权限判定引擎"。

## 解决方案

引入 **`.claw/permissions.yaml`** 作为外部权限策略文件，支持三态动作（`allow` / `ask` / `deny`），按工具分类。YAML 变更后无需重启，下次 Middleware 触发时自动重载（基于 mtime 检测）。

### 配置文件 Schema

```yaml
# .claw/permissions.yaml
# 危险命令拦截规则。按工具分类，规则顺序匹配（首条命中即返回）。
# 字段：
#   - tool: 工具名（bash / write_file / edit_file / read_file / list_dir / *）
#   - action: 三态之一（allow / ask / deny）
#   - pattern: 匹配该工具 parameters 的正则或 glob（可选；缺省 = 整工具一刀切）
#   - reason: 命中后写入 ToolResult 的解释文案（可选）

version: 1
rules:
  # ===== bash =====
  - tool: bash
    action: deny
    pattern: 'rm\s+(-[a-z]*f[a-z]*\s+|.*-rf)'    # 任何含 rm -rf 的命令
    reason: "级联删除不可逆，已被系统拒绝。请用 trash 工具或先 mv 到回收站。"

  - tool: bash
    action: deny
    pattern: ':\(\)\s*\{'                            # fork bomb
    reason: "Fork bomb：检测到危险的 shell 函数炸弹"

  - tool: bash
    action: ask
    pattern: '\bsudo\b'
    reason: "提权操作需要人类管理员批准"

  - tool: bash
    action: ask
    pattern: '\b(curl|wget)\s+.*\|\s*(sh|bash)'      # 远程脚本直跑
    reason: "远程脚本直跑是高危操作，请人工确认"

  # ===== write_file / edit_file =====
  - tool: write_file
    action: ask
    pattern: '(requirements\.txt|pyproject\.toml|package\.json|Cargo\.go\.mod)$'
    reason: "修改依赖清单需要人工确认"

  - tool: '*'                                          # 通配：所有写类工具
    action: deny
    pattern: '\.git/'                                  # 任何 .git/ 路径都不许写
    reason: "禁止修改 .git 目录"

  # ===== 默认放行（无规则命中时） =====
  - tool: read_file
    action: allow
  - tool: list_dir
    action: allow
  - tool: read_skill
    action: allow
```

### 关键设计决策

1. **三态语义（allow / ask / deny）**
   - **deny**：直接拦截，不送审批。ToolResult 标 `is_error=True`，含 reason。
   - **ask**：挂起 Middleware，等待 `ApprovalManager` 异步审批。ToolResult 含人类拒绝理由。
   - **allow**：放行，不调审批。

2. **规则按声明顺序匹配，首条命中即返回**
   - 避免"deny 后又被 allow 兜底放行"的歧义
   - 写法上：把"具体规则"放前，"通配规则"放后

3. **`tool: '*'` 通配符**
   - 适用于"对一类操作统一定义"的场景（如"所有写类工具都不许碰 .git/"）

4. **`pattern` 字段可选**
   - 缺省 `pattern` → 整工具一刀切
   - 填了 → 用 `re.search(pattern, ...) + 工具参数序列化` 匹配
   - 工具参数序列化用 `json.dumps(arguments, sort_keys=True, ensure_ascii=False)`——顺序无关、Unicode 安全

5. **热加载（mtime 检测）**
   - 每次 `PermissionsConfig` 评估时，检查 YAML 文件的 mtime
   - 若 mtime 比上次加载时新，重新解析
   - **不需要后台线程**（简单可靠），代价是每次评估多一次 `os.stat`
   - 生产可换 inotify / watchgod 实现真正的 push 通知（参考演进方向）

6. **配置文件不存在时退回内置默认**
   - 内置默认（"hardcoded"）保留为 `DEFAULT_RULES`，向后兼容老项目
   - 只要 `.claw/permissions.yaml` 存在，就**完全覆盖**内置默认

7. **API 兼容：保留 `is_dangerous_command` 旧入口**
   - 原 `approval.is_dangerous_command` 改为"薄壳"，内部委托给 `PermissionsConfig` 单例
   - 已有的 Middleware / 测试代码不用改

8. **规则不覆盖工具自身的安全检查**
   - 写文件越过工作区、edit_file 找不到 old_text 等：这些是工具内 `PermissionError` / `ValueError`，由 Error Recovery 处理
   - Permissions 只在"工具自己会成功但后果不可逆"的层面加一道闸

## Python 模块映射

```
src/tiny_claw/
├── schema/
│   └── permission.py        # 【就位】PermissionAction(StrEnum)：ALLOW/ASK/DENY
└── human_in_the_loop/
    ├── approval.py         # is_dangerous_command 薄壳 → GlobalPermissions.evaluate()
    ├── permissions.py      # PermissionsConfig + Rule + YAML 解析 + mtime 热加载
    ├── middleware.py       # MiddlewareChain 评估入口（用 PermissionAction 三态）
    ├── human_channel.py    # HumanChannel 抽象 + StdinHumanChannel（CLI 实现）
    └── defaults.py         # build_default_chain() 默认装配
```

关键定位：

- **`PermissionAction` 在 `schema/`** —— 这是跨子模块共享的"协议"（middleware / approval / permissions / tools 都要 import）
- **`PermissionsConfig` 在 `human_in_the_loop/`** —— 与 approval 强耦合，**整个包是一组人机协同概念**（见 [docs/20-middleware-approval.md](20-middleware-approval.md) 的"设计模式识别"小节）
- **没有顶层 shim** —— `human_in_the_loop/` 是最终落点；项目内部所有引用统一从 `tiny_claw.human_in_the_loop import ...`

## 关键接口

```python
# src/tiny_claw/human_in_the_loop/permissions.py

from tiny_claw.schema import PermissionAction  # 枚举：ALLOW/ASK/DENY

@dataclass(frozen=True, slots=True)
class Rule:
    tool: str                 # 工具名或 "*"
    action: PermissionAction  # 三态之一
    pattern: str | None = None
    reason: str = ""

class PermissionsConfig:
    def __init__(self, config_path: Path | None = None) -> None:
        # 构造时自动尝试加载 config_path（如果存在）
        # 维护 _rules + _mtime

    def evaluate(self, tool_name: str, arguments: dict) -> tuple[PermissionAction, str]:
        """返回 (action, reason)。

        - 若 config_path 存在且 mtime 比上次新，自动重载
        - 遍历 self._rules，首条命中即返回
        - 全部未命中：返回 (ALLOW, "")
        """

    def reload(self) -> None: ...
    @property
    def mtime(self) -> float | None: ...

# 全局单例（CLI 启动时通过 set_permissions_config 替换）
GlobalPermissions = PermissionsConfig(config_path=None)


def set_permissions_config(work_dir: Path) -> PermissionsConfig:
    """探测 work_dir/.claw/permissions.yaml；存在则返回新 config，不存在用默认。"""
    global GlobalPermissions
    yaml_path = work_dir / ".claw" / "permissions.yaml"
    if yaml_path.is_file():
        GlobalPermissions = PermissionsConfig(config_path=yaml_path)
    return GlobalPermissions


# 兼容旧代码的薄壳入口（在 approval.py 中）
def is_dangerous_command(tool_name: str, arguments: dict) -> PermissionAction:
    """委托给 GlobalPermissions.evaluate()。返回 PermissionAction 枚举。"""
```

注意：

- **`action` 字段类型是 `PermissionAction` 枚举**（来自 `schema/permission.py`），不是字符串 `Literal[...]`。`PermissionAction` 是 `StrEnum`，可直接当字符串比较（`got == "deny"` 通过）。
- **`evaluate` 返回 `(PermissionAction, str)`** —— 调用方用 `result.action == PermissionAction.DENY` 判断，或 `result.action == DENY`（import 后的短名）。
- **`is_dangerous_command` 保留是为了兼容旧 import 路径**（`from tiny_claw.human_in_the_loop import is_dangerous_command`），CLI 不直接调它，是 `defaults.build_default_dangerous_command_mw` 内部用。

## 实现步骤

1. **`schema/permission.py`** 定义 `PermissionAction(StrEnum)`：ALLOW / ASK / DENY（**已就位**）。
2. **`human_in_the_loop/permissions.py`**：
   - `Rule` dataclass（`frozen=True, slots=True`）
   - `PermissionsConfig` 类
   - `DEFAULT_RULES` 常量（v1 硬编码兜底）
   - `load_yaml(path)` 解析 `.claw/permissions.yaml`
   - 全局 `GlobalPermissions` 单例 + `set_permissions_config(work_dir)`
3. **`human_in_the_loop/approval.py`**：保留 `is_dangerous_command` 薄壳委托给 `GlobalPermissions`。
4. **`human_in_the_loop/middleware.py`** + **`defaults.py`**：`build_default_dangerous_command_mw` 把 `is_dangerous_command` 包成 `MiddlewareFunc`。
5. **`cli.py`**：启动时调 `set_permissions_config(work_dir)`，构造 `MiddlewareChain` 注入到 `ToolRegistry.set_middleware_chain`。
6. **`.claw/permissions.example.yaml`** 示例文件（可选；不强制落到工作区）。
7. **更新 `AGENTS.md`** 的"已实现章节"。

## 验证方式

### 1. 单元测试（MockProvider，必跑）

在 `tests/test_permissions.py` 中覆盖：

| 测试 | 验证内容 |
|------|---------|
| `test_rule_with_pattern_matches_via_regex` | pattern 正则能匹配 args |
| `test_rule_with_pattern_matches_against_serialized_args` | pattern 匹配的是 JSON 序列化后的 args |
| `test_rule_without_pattern_matches_whole_tool` | 无 pattern 时整工具一刀切 |
| `test_wildcard_tool_matches_all` | `tool: '*'` 通配所有 |
| `test_first_matching_rule_wins` | 多条规则按声明顺序匹配，首条命中即返回 |
| `test_deny_short_circuits_ask` | deny 命中后不继续匹配（即便后面有 ask） |
| `test_default_rules_cover_critical_cases` | 内置默认至少覆盖 rm -rf / sudo / dd 等关键场景 |
| `test_load_yaml_round_trip` | 写一个临时 YAML，load 后 evaluate 行为符合预期 |
| `test_hot_reload_on_mtime_change` | 改 YAML 文件后再次 evaluate 自动 reload（无需重启） |
| `test_missing_yaml_uses_defaults` | YAML 不存在时退回内置默认 |
| `test_invalid_yaml_raises_actionable_error` | YAML 语法错误时抛 ValueError，含文件名与行号 |
| `test_engine_uses_loaded_yaml_rules` | Engine 集成：CLI 设置 config 后，Middleware 评估用新规则 |

### 2. 真实场景（可选）

```bash
mkdir -p /tmp/perm-demo/.claw
cat > /tmp/perm-demo/.claw/permissions.yaml <<'EOF'
version: 1
rules:
  - tool: bash
    action: deny
    pattern: '\bkubectl\s+delete\b'
    reason: "禁止删除 k8s 资源"
  - tool: bash
    action: allow
EOF

# Agent 会用上面的规则评估
python main.py --provider openai-compatible \
  --prompt "kubectl delete pod xxx" \
  --dir /tmp/perm-demo
```

验证：模型发出的 `kubectl delete` 应被 deny，ToolResult 含"禁止删除 k8s 资源"。

## 局限性与演进方向

- **mtime 轮询 vs push 通知**。当前每次 evaluate 走 `os.stat`，简单可靠。生产可换 inotify / watchgod 实现真正的 push，但要引入后台线程与跨平台兼容性。
- **YAML 体积膨胀**。规则上千条时，每次重载全量解析会比较慢。生产可以做"按 tool 分类的增量加载"。
- **规则冲突的优先级**。如果两个 YAML 冲突（如全局默认 + 工作区覆盖），当前是"工作区完全覆盖"。生产可以引入"分层合并"（`global defaults` ← `work_dir overlay` ← `user overrides`）。
- **pattern 只能写正则 / 整匹配**。复杂场景（如"匹配 args 中任意一个 key 的 value"）需要写自定义函数。生产可扩展 `matcher: builtin:contains / builtin:glob / custom:python` 等。
- **没有 dry-run 模式**。改了 YAML 不知道会不会误伤合法命令。生产可以加 `permissions.test --tool bash --args "..."` 命令行做"试运行"。

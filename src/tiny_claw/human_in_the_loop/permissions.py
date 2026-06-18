"""可配置 + 热加载的危险命令拦截规则。

参考 docs/21-permissions-yaml.md。

为什么放在 tools/ 而不是顶层：
- 与 tools/approval.py 同目录：approval.is_dangerous_command 委托给 GlobalPermissions
- 与 tools/registry.py 共享 "MiddlewareFunc -> action 三态" 概念
- 实际引用点只有 tools/approval.py 和 cli.py（启动时切换 config），没有"跨多模块"

设计：
- .claw/permissions.yaml 定义 rules，每条 rule 是 (tool, action, pattern?, reason?)
- action 三态：allow / ask / deny（枚举定义在 schema/permission.py）
- 每次 evaluate() 检查 YAML mtime，若变化则重载
- 全局单例 GlobalPermissions，CLI 启动时 set_permissions_config(work_dir) 切换
"""

from __future__ import annotations

import json
import re
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# 三态 Action 枚举从 schema 导入（单一来源）
from tiny_claw.schema import ALLOW, ASK, DENY, PermissionAction

# 向后兼容：旧代码用 ALLOW/ASK/DENY 常量名
Action = PermissionAction
__all__ = [
    "ALLOW",
    "ASK",
    "DENY",
    "Action",
    "Rule",
    "PermissionsConfig",
    "load_yaml",
    "set_permissions_config",
    "GlobalPermissions",
    "is_dangerous_command",
    "DEFAULT_RULES",
]


@dataclass(frozen=True, slots=True)
class Rule:
    tool: str                  # 工具名或 "*"
    action: Action
    pattern: str | None = None  # 正则（针对 args 序列化串）
    reason: str = ""           # 命中后注入 ToolResult 的文案


# 内置默认规则——保留 v1 的硬编码逻辑，向后兼容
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
    Rule(tool="bash", action=ASK, pattern=r"\brm\s+", reason="删除文件需要人类管理员批准"),
    Rule(tool="bash", action=ASK, pattern=r"\bsudo\b", reason="提权操作需要人类管理员批准"),
    Rule(tool="bash", action=ASK, pattern=r"\bchmod\s+777\b", reason="放开全部权限需要确认"),
    Rule(tool="bash", action=ASK, pattern=r"\bdrop\s+", reason="数据库 drop 需要确认"),
    Rule(tool="bash", action=ASK, pattern=r"\btruncate\s+", reason="数据库 truncate 需要确认"),
    Rule(
        tool="bash",
        action=ASK,
        pattern=r"\b(curl|wget)\s+.*\|\s*(sh|bash)",
        reason="远程脚本直跑是高危操作",
    ),
    Rule(tool="bash", action=ASK, pattern=r"\bkill\s+-9\b", reason="强杀进程需要确认"),
    # 写类工具的敏感路径
    # 注意：pattern 匹配的是 args 序列化后的 JSON 串（如 {"path": "requirements.txt", ...}），
    # 不能用 $ 锚定行尾（JSON 串后面是 " 不是换行），用 \b 单词边界
    Rule(
        tool="write_file",
        action=ASK,
        pattern=r"\b(requirements\.txt|pyproject\.toml|package\.json|Cargo\.toml|go\.mod)\b",
        reason="修改依赖清单需要确认",
    ),
    Rule(
        tool="edit_file",
        action=ASK,
        pattern=r"\b(requirements\.txt|pyproject\.toml|package\.json|Cargo\.toml|go\.mod)\b",
        reason="修改依赖清单需要确认",
    ),
    # 纯读工具默认放行
    Rule(tool="read_file", action=ALLOW),
    Rule(tool="list_dir", action=ALLOW),
    Rule(tool="read_skill", action=ALLOW),
)


def _serialize_args(arguments: dict[str, Any] | None) -> str:
    """把工具参数序列化成稳定字符串供 pattern 匹配。"""
    if not arguments:
        return ""
    try:
        return json.dumps(arguments, sort_keys=True, ensure_ascii=False, default=str)
    except Exception:
        return str(arguments)


class PermissionsConfig:
    """单实例：维护当前 rules + 源文件 mtime，支持热加载。"""

    def __init__(self, config_path: Path | None = None) -> None:
        self._config_path = config_path
        self._rules: tuple[Rule, ...] = DEFAULT_RULES
        self._mtime: float | None = None
        self._lock = threading.RLock()
        if config_path is not None and config_path.is_file():
            self._try_reload()

    # ----------------- 公开 API -----------------

    def evaluate(self, tool_name: str, arguments: dict[str, Any]) -> tuple[Action, str]:
        """评估：返回 (action, reason)。

        - 若 config_path 存在且 mtime 变了，自动重载
        - 遍历 self._rules，首条命中即返回
        - 全部未命中：返回 (ALLOW, "")
        """
        self._maybe_reload()
        serialized = _serialize_args(arguments)
        with self._lock:
            rules = self._rules
        return self._match(tool_name, serialized, rules)

    def reload(self) -> None:
        """强制重载。"""
        with self._lock:
            self._try_reload()

    @property
    def config_path(self) -> Path | None:
        return self._config_path

    @property
    def mtime(self) -> float | None:
        with self._lock:
            return self._mtime

    @property
    def rule_count(self) -> int:
        with self._lock:
            return len(self._rules)

    # ----------------- 内部 -----------------

    def _maybe_reload(self) -> None:
        path = self._config_path
        if path is None or not path.is_file():
            return
        try:
            current_mtime = path.stat().st_mtime
        except OSError:
            return
        with self._lock:
            if self._mtime != current_mtime:
                self._try_reload()

    def _try_reload(self) -> None:
        path = self._config_path
        if path is None or not path.is_file():
            return
        try:
            new_rules = load_yaml(path)
        except Exception as exc:
            # 加载失败：保留旧规则，不要把整个 Middleware 链打挂
            # 上层会用默认规则兜底
            import logging

            logging.getLogger(__name__).warning(
                "加载 %s 失败，保留旧规则：%s", path, exc,
            )
            return
        with self._lock:
            self._rules = new_rules
            self._mtime = path.stat().st_mtime

    @staticmethod
    def _match(
        tool_name: str, serialized_args: str, rules: tuple[Rule, ...]
    ) -> tuple[Action, str]:
        for rule in rules:
            if rule.tool != "*" and rule.tool != tool_name:
                continue
            if rule.pattern is None:
                # 整工具一刀切
                return rule.action, rule.reason
            try:
                if re.search(rule.pattern, serialized_args):
                    return rule.action, rule.reason
            except re.error:
                # 坏 pattern 静默跳过（避免污染整条 Middleware 链）
                continue
        return ALLOW, ""


# ----------------- YAML 加载 -----------------

def load_yaml(path: Path) -> tuple[Rule, ...]:
    """从 YAML 文件加载 rules。

    YAML schema（最小化）:
        version: 1
        rules:
          - tool: bash
            action: deny
            pattern: '...'
            reason: '...'
    """
    try:
        import yaml  # type: ignore
    except ImportError as exc:
        raise ImportError(
            "读取 .claw/permissions.yaml 需要 PyYAML，请 `pip install pyyaml`"
        ) from exc

    with open(path, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f)

    if not isinstance(data, dict):
        raise ValueError(f"{path} 顶层必须是 mapping")

    raw_rules = data.get("rules")
    if raw_rules is None:
        raise ValueError(f"{path} 缺少 'rules' 字段")
    if not isinstance(raw_rules, list):
        raise ValueError(f"{path} 的 'rules' 字段必须是 list")

    parsed: list[Rule] = []
    for idx, r in enumerate(raw_rules):
        if not isinstance(r, dict):
            raise ValueError(f"{path} 第 {idx + 1} 条 rule 必须是 mapping")
        tool = r.get("tool")
        action = r.get("action")
        if not isinstance(tool, str) or not tool:
            raise ValueError(f"{path} 第 {idx + 1} 条 rule 缺少 'tool'")
        if action not in ("allow", "ask", "deny"):
            raise ValueError(
                f"{path} 第 {idx + 1} 条 rule 的 'action' 必须是 allow/ask/deny 之一"
            )
        pattern = r.get("pattern")
        if pattern is not None and not isinstance(pattern, str):
            raise ValueError(f"{path} 第 {idx + 1} 条 rule 的 'pattern' 必须是字符串")
        reason = r.get("reason", "")
        if not isinstance(reason, str):
            reason = str(reason)
        parsed.append(
            Rule(
                tool=tool,
                action=action,  # type: ignore[arg-type]
                pattern=pattern,
                reason=reason,
            )
        )
    return tuple(parsed)


# ----------------- 全局单例 + 工作区切换 -----------------

GlobalPermissions = PermissionsConfig(config_path=None)


def set_permissions_config(work_dir: Path) -> PermissionsConfig:
    """探测 work_dir/.claw/permissions.yaml，返回对应 config 并替换全局。

    - 存在：用该 YAML
    - 不存在：返回默认 config（保持 GlobalPermissions 不变）
    """
    global GlobalPermissions

    yaml_path = work_dir / ".claw" / "permissions.yaml"
    if yaml_path.is_file():
        GlobalPermissions = PermissionsConfig(config_path=yaml_path)
    return GlobalPermissions


def is_dangerous_command(tool_name: str, arguments: dict[str, Any]) -> Action:
    """向后兼容的薄壳入口：委托给 GlobalPermissions。

    旧的 is_dangerous_command 返回 "allow"/"ask"/"deny" 三态字符串，
    行为不变。
    """
    action, _reason = GlobalPermissions.evaluate(tool_name, arguments)
    return action

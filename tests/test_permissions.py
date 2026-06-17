"""PermissionsConfig 单元测试 + Engine 集成测试。

参考 docs/21-permissions-yaml.md。
"""

from __future__ import annotations

import time
from pathlib import Path

from tiny_claw.human_in_the_loop import (
    ALLOW,
    ASK,
    DENY,
    DEFAULT_RULES,
    GlobalPermissions,
    Rule,
    set_permissions_config,
)


# ============== 默认规则（v1 兼容） ==============


def test_default_rules_cover_critical_cases() -> None:
    """内置默认至少覆盖 rm -rf / sudo / dd 等关键场景。"""
    from tiny_claw.human_in_the_loop import is_dangerous_command

    assert is_dangerous_command("bash", {"command": "rm -rf /etc/foo"}) == DENY
    assert is_dangerous_command("bash", {"command": "dd if=/dev/zero of=/dev/sda"}) == DENY
    assert is_dangerous_command("bash", {"command": "sudo apt update"}) == ASK
    assert is_dangerous_command("bash", {"command": "ls -la"}) == ALLOW
    assert is_dangerous_command("read_file", {"path": "x.txt"}) == ALLOW


def test_default_rules_match_sensitive_file_paths() -> None:
    """回归测试：写敏感路径（requirements.txt / pyproject.toml 等）必须 ASK。

    之前 pattern 用了 $ 锚定行尾但 args 是 JSON 序列化串，$ 永远不匹配
    → bug 长期未被发现。改用 \b 后必须能命中。
    """
    from tiny_claw.human_in_the_loop import is_dangerous_command

    # 写工具 + 敏感路径 → ASK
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


# ============== Rule + 匹配 ==============


def test_rule_with_pattern_matches_via_regex() -> None:
    rules = (Rule(tool="bash", action=DENY, pattern=r"rm.*-rf"),)
    cfg = PermissionsConfig.__new__(PermissionsConfig)
    cfg._rules = rules
    action, _ = cfg._match("bash", "rm -rf /tmp", rules)  # type: ignore[attr-defined]
    assert action == DENY


def test_rule_with_pattern_matches_against_serialized_args() -> None:
    """pattern 匹配的是 JSON 序列化后的 args（顺序无关、Unicode 安全）。"""
    rules = (Rule(tool="bash", action=DENY, pattern=r"kubectl delete"),)
    cfg = PermissionsConfig.__new__(PermissionsConfig)
    action, _ = cfg._match(  # type: ignore[attr-defined]
        "bash", '{"command": "kubectl delete pod xxx", "dry_run": true}', rules
    )
    assert action == DENY


def test_rule_without_pattern_matches_whole_tool() -> None:
    rules = (Rule(tool="write_file", action=ASK),)
    cfg = PermissionsConfig.__new__(PermissionsConfig)
    action, reason = cfg._match(  # type: ignore[attr-defined]
        "write_file", '{"path": "foo.txt", "content": "x"}', rules
    )
    assert action == ASK
    assert reason == ""


def test_wildcard_tool_matches_all() -> None:
    rules = (Rule(tool="*", action=DENY, pattern=r"\.git/"),)
    cfg = PermissionsConfig.__new__(PermissionsConfig)
    a1, _ = cfg._match("write_file", '{"path": ".git/config"}', rules)  # type: ignore[attr-defined]
    a2, _ = cfg._match("edit_file", '{"path": ".git/HEAD"}', rules)  # type: ignore[attr-defined]
    assert a1 == DENY
    assert a2 == DENY


def test_first_matching_rule_wins() -> None:
    """多条规则按声明顺序匹配，首条命中即返回。"""
    rules = (
        Rule(tool="bash", action=DENY, pattern=r"dangerous"),
        Rule(tool="bash", action=ALLOW, pattern=r".*"),
    )
    cfg = PermissionsConfig.__new__(PermissionsConfig)
    action, _ = cfg._match(  # type: ignore[attr-defined]
        "bash", "do dangerous thing", rules
    )
    assert action == DENY  # 命中首条，不会被后续 allow 覆盖


def test_deny_short_circuits_ask() -> None:
    rules = (
        Rule(tool="bash", action=ASK, pattern=r".*"),
        Rule(tool="bash", action=DENY, pattern=r"rm"),
    )
    cfg = PermissionsConfig.__new__(PermissionsConfig)
    action, _ = cfg._match(  # type: ignore[attr-defined]
        "bash", "rm -rf /tmp", rules
    )
    # 首条 ask 命中，应返回 ask；deny 不会覆盖
    assert action == ASK


def test_no_match_returns_allow() -> None:
    rules = (Rule(tool="bash", action=DENY, pattern=r"dangerous"),)
    cfg = PermissionsConfig.__new__(PermissionsConfig)
    action, reason = cfg._match(  # type: ignore[attr-defined]
        "bash", "safe command", rules
    )
    assert action == ALLOW
    assert reason == ""


def test_invalid_pattern_does_not_crash() -> None:
    """坏 pattern 静默跳过，避免污染整条 Middleware 链。"""
    rules = (Rule(tool="bash", action=DENY, pattern=r"[invalid"),)
    cfg = PermissionsConfig.__new__(PermissionsConfig)
    action, _ = cfg._match(  # type: ignore[attr-defined]
        "bash", "anything", rules
    )
    assert action == ALLOW  # 坏 pattern 被跳过


# ============== YAML 加载 ==============


def test_load_yaml_round_trip(tmp_path: Path) -> None:
    yaml = tmp_path / "permissions.yaml"
    yaml.write_text(
        """
version: 1
rules:
  - tool: bash
    action: deny
    pattern: "kubectl delete"
    reason: "禁止删除 k8s 资源"
  - tool: write_file
    action: ask
  - tool: read_file
    action: allow
""",
        encoding="utf-8",
    )
    from tiny_claw.human_in_the_loop.permissions import load_yaml

    rules = load_yaml(yaml)
    assert len(rules) == 3
    assert rules[0].action == DENY
    assert rules[1].action == ASK and rules[1].pattern is None
    assert rules[2].action == ALLOW


def test_missing_yaml_uses_defaults(tmp_path: Path) -> None:
    """YAML 不存在时退回内置默认。"""
    cfg = PermissionsConfig(config_path=tmp_path / "nope.yaml")
    assert cfg.rule_count == len(DEFAULT_RULES)
    action, _ = cfg.evaluate("bash", {"command": "sudo xxx"})
    assert action == ASK  # 默认规则能命中


def test_invalid_yaml_raises_actionable_error(tmp_path: Path) -> None:
    from tiny_claw.human_in_the_loop.permissions import load_yaml

    yaml = tmp_path / "bad.yaml"
    yaml.write_text("not_a_valid_mapping\n  - broken", encoding="utf-8")
    try:
        load_yaml(yaml)
    except ValueError as exc:
        assert "rules" in str(exc) or "mapping" in str(exc)
    except Exception as exc:
        # yaml.YAMLError 也接受（PyYAML 抛 ReaderError）
        assert "bad.yaml" in str(exc) or "mapping" in str(exc)


# ============== 热加载 ==============


def test_hot_reload_on_mtime_change(tmp_path: Path) -> None:
    yaml = tmp_path / "permissions.yaml"
    yaml.write_text(
        """
version: 1
rules:
  - tool: bash
    action: ask
    pattern: "rm"
""",
        encoding="utf-8",
    )
    cfg = PermissionsConfig(config_path=yaml)
    a1, _ = cfg.evaluate("bash", {"command": "rm -rf /tmp"})
    assert a1 == ASK

    # 改 YAML：action 改成 deny
    time.sleep(1.1)  # Windows mtime 精度通常是 1-2s
    yaml.write_text(
        """
version: 1
rules:
  - tool: bash
    action: deny
    pattern: "rm"
""",
        encoding="utf-8",
    )
    a2, _ = cfg.evaluate("bash", {"command": "rm -rf /tmp"})
    assert a2 == DENY, "应该热加载新规则"


def test_no_reload_when_yaml_unchanged(tmp_path: Path) -> None:
    yaml = tmp_path / "permissions.yaml"
    yaml.write_text(
        "version: 1\nrules:\n  - tool: bash\n    action: deny\n",
        encoding="utf-8",
    )
    cfg = PermissionsConfig(config_path=yaml)
    mtime1 = cfg.mtime
    # 多次 evaluate 不应重载
    for _ in range(5):
        cfg.evaluate("bash", {"command": "ls"})
    assert cfg.mtime == mtime1


# ============== set_permissions_config（CLI 集成） ==============


def test_set_permissions_config_loads_workspace_yaml(tmp_path: Path) -> None:
    (tmp_path / ".claw").mkdir()
    (tmp_path / ".claw" / "permissions.yaml").write_text(
        """
version: 1
rules:
  - tool: bash
    action: ask
    pattern: "my-custom-pattern"
    reason: "工作区自定义规则"
""",
        encoding="utf-8",
    )
    cfg = set_permissions_config(tmp_path)
    a, r = cfg.evaluate("bash", {"command": "echo my-custom-pattern hello"})
    assert a == ASK
    assert "工作区自定义规则" in r


def test_set_permissions_config_falls_back_to_defaults(tmp_path: Path) -> None:
    """工作区无 .claw/permissions.yaml 时返回默认 config。"""
    cfg = set_permissions_config(tmp_path)
    assert cfg.config_path is None or not cfg.config_path.is_file()
    a, _ = cfg.evaluate("bash", {"command": "sudo apt update"})
    assert a == ASK  # 默认规则仍然有效


# ============== Engine 集成 ==============


def test_engine_uses_loaded_yaml_rules(tmp_path: Path) -> None:
    """Engine 集成：CLI set 后，Middleware 评估用新规则。"""
    import threading

    from tiny_claw.human_in_the_loop import GlobalApprovalMgr
    from tiny_claw.engine import AgentEngine
    from tiny_claw.provider import LLMProvider
    from tiny_claw.reporter import Reporter
    from tiny_claw.schema import Message, Role, ToolCall
    from tiny_claw.session import Session
    from tiny_claw.tools import BaseTool, ToolRegistry

    # 自定义工作区 yaml
    workdir = tmp_path / "workspace"
    workdir.mkdir()
    (workdir / ".claw").mkdir()
    (workdir / ".claw" / "permissions.yaml").write_text(
        """
version: 1
rules:
  - tool: bash
    action: deny
    pattern: "forbidden-in-this-workspace"
    reason: "工作区 yaml 拒绝"
""",
        encoding="utf-8",
    )
    set_permissions_config(workdir)

    class BashEchoTool(BaseTool):
        @property
        def name(self) -> str:
            return "bash"

        def definition(self):  # type: ignore[override]
            from tiny_claw.schema import ToolDefinition

            return ToolDefinition(
                name=self.name, description="d", input_schema={"type": "object"}
            )

        def execute(self, arguments: dict) -> str:
            return "ok"

    class StubProvider(LLMProvider):
        def __init__(self) -> None:
            self.captured = []
            self._replies = [
                Message(
                    role=Role.ASSISTANT,
                    content="run",
                    tool_calls=[
                        ToolCall(
                            id="call_001",
                            name="bash",
                            arguments={"command": "forbidden-in-this-workspace"},
                        )
                    ],
                ),
                Message(role=Role.ASSISTANT, content="done"),
            ]
            self._idx = 0

        def generate(self, messages, available_tools):
            self.captured.append(
                [Message(role=m.role, content=m.content, tool_call_id=m.tool_call_id) for m in messages]
            )
            reply = (
                self._replies[self._idx]
                if self._idx < len(self._replies)
                else Message(role=Role.ASSISTANT, content="(end)")
            )
            self._idx += 1
            return reply

    class NoopReporter(Reporter):
        def on_thinking(self) -> None: ...
        def on_tool_call(self, n: str, a: dict) -> None: ...
        def on_tool_result(self, n: str, o: str, e: bool) -> None: ...
        def on_message(self, c: str) -> None: ...
        def send_approval_request(self, *a, **k) -> None: ...

    reg = ToolRegistry()
    reg.register(BashEchoTool())

    def mw(call):
        from tiny_claw.human_in_the_loop import is_dangerous_command

        return is_dangerous_command(call.name, dict(call.arguments or {}))

    reg.use(mw)

    engine = AgentEngine(
        provider=StubProvider(),
        registry=reg,
        enable_thinking=False,
    )
    session = Session(session_id="perm", work_dir=workdir)
    session.append(Message(role=Role.USER, content="run"))
    engine.run_once(session, reporter=NoopReporter())

    # 验证 ToolResult 含工作区自定义 reason
    last_tr = next(
        m for m in reversed(session._history)
        if m.role == Role.USER and m.tool_call_id == "call_001"
    )
    assert "工作区 yaml 拒绝" in last_tr.content

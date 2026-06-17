"""人机协同包：把"工具执行链中需要人类介入的判定与通信"集中管理。

模块组成：
- middleware:     MiddlewareFunc / MiddlewareChain（抽象判定流程）
- approval:       ApprovalManager（异步审批编排，worker 线程阻塞 + Event 唤醒）
- permissions:    PermissionsConfig（规则匹配 + YAML 加载 + 热加载）
- human_channel:  HumanChannel（人类双向通信抽象；CLI / Feishu / Web 各实现）
- defaults:       build_default_chain()（CLI 启动时挂载的默认链）

为什么单独成包而不是放在 tools/：
- 之前 tools/registry.py 把 MiddlewareFunc / use() / 审批调用全塞进去
  → 违反"单一职责"，registry.py 应该只关心"工具路由 + 执行"
- approval / permissions / human_channel 是**一组**完整概念
  → 抽到 human_in_the_loop/ 一起内聚
- schema.PermissionAction 是跨子模块共享的"协议"，已经在 schema/ 顶层

参考 docs/20-middleware-approval.md 与 docs/21-permissions-yaml.md。
"""

from tiny_claw.human_in_the_loop.approval import (
    ApprovalManager,
    GlobalApprovalMgr,
    is_dangerous_command,
)
from tiny_claw.human_in_the_loop.defaults import (
    build_default_chain,
    build_default_dangerous_command_mw,
)
from tiny_claw.human_in_the_loop.human_channel import (
    HumanChannel,
    StdinHumanChannel,
    get_current_human_channel,
    set_current_human_channel,
)
from tiny_claw.human_in_the_loop.middleware import (
    MiddlewareChain,
    MiddlewareDecision,
    MiddlewareFunc,
    get_global_chain,
    reset_global_chain,
)
from tiny_claw.human_in_the_loop.permissions import (
    DEFAULT_RULES,
    GlobalPermissions,
    Rule as PermissionRule,
    set_permissions_config,
)

__all__ = [
    "ApprovalManager",
    "DEFAULT_RULES",
    "GlobalApprovalMgr",
    "GlobalPermissions",
    "HumanChannel",
    "MiddlewareChain",
    "MiddlewareDecision",
    "MiddlewareFunc",
    "PermissionRule",
    "StdinHumanChannel",
    "build_default_chain",
    "build_default_dangerous_command_mw",
    "get_current_human_channel",
    "get_global_chain",
    "is_dangerous_command",
    "reset_global_chain",
    "set_current_human_channel",
    "set_permissions_config",
]

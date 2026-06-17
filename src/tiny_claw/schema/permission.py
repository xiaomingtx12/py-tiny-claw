"""权限相关枚举。

为什么单独放在 schema/ 而不是 permissions.py：
- PermissionAction 是跨模块共享的"协议"（tools/registry、reporter/、
  permissions/ 都要 import）
- schema/ 是项目内"统一数据结构层"——和 Role/ToolCall 同一类东西
- 放顶层 permissions.py 会导致 cli.py / tools/registry.py 都得反向
  依赖 permissions 模块，破坏单一职责
"""

from __future__ import annotations

from enum import StrEnum


class PermissionAction(StrEnum):
    """工具调用的三态权限判定。

    - ALLOW: YOLO 放行，工具直接执行
    - ASK:   挂起 Middleware，等待人工审批
    - DENY:  直接拦截，不送审批
    """

    ALLOW = "allow"
    ASK = "ask"
    DENY = "deny"


# 兼容别名：旧代码用 ALLOW/ASK/DENY 大写常量名
ALLOW = PermissionAction.ALLOW
ASK = PermissionAction.ASK
DENY = PermissionAction.DENY

"""人机协同的默认组件。

- build_default_dangerous_command_mw: 把"危险命令拦截"包装为 MiddlewareFunc
- build_default_chain(): 装配一个包含默认 Middleware 的链

参考 docs/20-middleware-approval.md 与 docs/21-permissions-yaml.md。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from tiny_claw.human_in_the_loop.middleware import (
    MiddlewareChain,
    MiddlewareFunc,
)
from tiny_claw.human_in_the_loop.permissions import is_dangerous_command
from tiny_claw.schema import PermissionAction, ToolCall

if TYPE_CHECKING:
    pass


def build_default_dangerous_command_mw() -> MiddlewareFunc:
    """构造"危险命令拦截"的 Middleware：把 PermissionsConfig 评估转成三态。"""

    def mw(call: ToolCall) -> PermissionAction:
        # is_dangerous_command 返回 PermissionAction 枚举
        return is_dangerous_command(call.name, dict(call.arguments or {}))

    return mw


def build_default_chain(include_dangerous_command: bool = True) -> MiddlewareChain:
    """装配默认 Middleware 链。"""
    chain = MiddlewareChain()
    if include_dangerous_command:
        chain.use(build_default_dangerous_command_mw())
    return chain

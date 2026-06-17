"""Middleware 链：人机协同的核心判定流程。

参考 docs/20-middleware-approval.md。

设计：
- MiddlewareFunc 是原子判定：拿到 ToolCall，返回三态 (allow / ask / deny)
- MiddlewareChain 把多个 Middleware 串成链
- 任何一个 deny / ask 都终止后续 Middleware
- ask 走 ApprovalManager 异步等人类回复
- 任何 MW 异常默认按 deny 处理（防御纵深）
- 完整的 Middleware 链交给 tools/registry.py 装配，本文件只定义抽象
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Callable

from tiny_claw.schema import ALLOW, ASK, DENY, PermissionAction

if TYPE_CHECKING:
    from tiny_claw.human_in_the_loop.approval import ApprovalManager
    from tiny_claw.schema import ToolCall

logger = logging.getLogger(__name__)


# Middleware 返回值（兼容字面量与 PermissionAction 枚举）
MiddlewareResult = PermissionAction


# Middleware 签名：拿到当前 ToolCall，返回三态判定
MiddlewareFunc = Callable[["ToolCall"], MiddlewareResult]


# Middleware 决策：deny 时携带拒绝原因
class MiddlewareDecision:
    # 使用__slots__来限制实例可以拥有的属性，以节省内存并提高性能
    __slots__ = ("action", "reason")

    # 初始化方法，用于创建MiddlewareDecision类的实例
    # 参数:
    #   action: 权限动作类型，类型为PermissionAction
    #   reason: 决策原因，类型为字符串，默认为空字符串
    def __init__(self, action: PermissionAction, reason: str = "") -> None:
        self.action = action  # 存储权限动作
        self.reason = reason  # 存储决策原因

    # 返回对象的字符串表示形式，方便调试和日志记录
    # 使用!r格式化选项确保输出的是对象的repr表示
    def __repr__(self) -> str:
        return f"MiddlewareDecision(action={self.action!r}, reason={self.reason!r})"


class MiddlewareChain:
    """Middleware 链：依次执行 MW，遇 deny/ask 立即终止。"""

    def __init__(self) -> None:
        self._middlewares: list[MiddlewareFunc] = []

    def use(self, mw: MiddlewareFunc) -> None:
        """挂载一个 Middleware。多次调用可形成链。"""
        self._middlewares.append(mw)

    @property
    def middlewares(self) -> list[MiddlewareFunc]:
        return list(self._middlewares)

    def evaluate(self, call: "ToolCall", approval_manager: "ApprovalManager") -> MiddlewareDecision:
        """遍历 MW 链；ask 走 approval_manager.wait_for_approval；deny 立即返回。"""
        for mw in self._middlewares:
            try:
                action = mw(call)
            except Exception as exc:
                # MW 自身异常 = 默认拒绝（防御纵深）
                logger.warning(
                    "[Middleware] MW 异常: %s，默认拒绝（call_id=%s）", exc, call.id
                )
                return MiddlewareDecision(
                    DENY, f"Middleware 异常: {exc}"
                )

            if action == DENY:
                logger.info(
                    "[Middleware] 拒绝 %s (call_id=%s)", call.name, call.id
                )
                return MiddlewareDecision(DENY, "该操作命中黑名单")

            if action == ASK:
                # 走人工审批
                allowed, reason = approval_manager.wait_for_approval(call)
                if not allowed:
                    logger.info(
                        "[Middleware] 人类拒绝 %s (call_id=%s, reason=%s)",
                        call.name, call.id, reason,
                    )
                    return MiddlewareDecision(DENY, f"人类拒绝：{reason}")
                # 批准后跳出 MW 链（不再继续后续 mw）
                logger.info(
                    "[Middleware] 人类批准 %s (call_id=%s)", call.name, call.id
                )
                break

            # allow：继续下一个 MW

        return MiddlewareDecision(ALLOW, "")


# 全局默认链（CLI 启动时挂载）
_global_chain: MiddlewareChain | None = None


def get_global_chain() -> MiddlewareChain:
    """获取全局 MiddlewareChain（单例）。"""
    global _global_chain
    if _global_chain is None:
        _global_chain = MiddlewareChain()
    return _global_chain


def reset_global_chain() -> None:
    """重置全局链（测试用）。"""
    global _global_chain
    _global_chain = None

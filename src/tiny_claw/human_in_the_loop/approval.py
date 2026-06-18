"""人工审批中枢：当 Middleware 标记某次工具调用为"ask"时，阻塞 Engine 当前
worker 线程，等待人类回复。

参考 docs/20-middleware-approval.md。

为什么放在 human_in_the_loop/ 而不是顶层 / tools/：
- 跟 Middleware / Permissions 同属"人机协同"概念
- 与 human_in_the_loop.MiddlewareChain / PermissionsConfig 紧耦合
- 不应该污染 tools/ 目录（tools/ 只关心"具体工具实现"）

设计要点：
- taskID 复用 ToolCall.id（模型生成的全局唯一 ID）
- 双层锁：RLock 保护 pending dict；Event 实现 worker 线程间阻塞/唤醒
- 通过 HumanChannel 抽象发审批请求（CLI / 飞书 / Web 不同实现）
- is_dangerous_command 委托给 human_in_the_loop.permissions.GlobalPermissions
"""

from __future__ import annotations

import threading
from typing import Any, TYPE_CHECKING

if TYPE_CHECKING:
    from tiny_claw.human_in_the_loop.human_channel import HumanChannel
    from tiny_claw.schema import PermissionAction
    from tiny_claw.schema import ToolCall


def is_dangerous_command(tool_name: str, arguments: dict[str, Any]) -> "PermissionAction":
    """判断工具调用是否需要拦截（薄壳，委托给 GlobalPermissions）。

    返回 PermissionAction 枚举值（PermissionAction 是 StrEnum，可直接当字符串比较）：
    - PermissionAction.DENY：黑名单命中，直接拦截（不送审批）
    - PermissionAction.ASK：可疑，送给人类审批
    - PermissionAction.ALLOW：放行
    """
    # 延迟导入避免循环
    from tiny_claw.human_in_the_loop.permissions import GlobalPermissions

    action, _reason = GlobalPermissions.evaluate(tool_name, arguments or {})
    return action


class ApprovalManager:
    """全局审批中枢：维护 taskID -> Event 映射。"""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        # key=taskID, value=(Event, result_holder)
        self._pending: dict[str, tuple[threading.Event, dict[str, Any]]] = {}

    def wait_for_approval(
        self,
        call: "ToolCall",
        channel: "HumanChannel | None" = None,
    ) -> tuple[bool, str]:
        """注册一个待审批任务，阻塞直到有人 resolve。

        返回 (allowed, reason)。reason 包含人类回复或 deny 默认文案。

        参数：
        - call: 触发审批的 ToolCall
        - channel: 人类通道；为 None 时从 get_current_human_channel() 拿
        """
        if channel is None:
            from tiny_claw.human_in_the_loop.human_channel import (
                get_current_human_channel,
            )
            channel = get_current_human_channel()

        event = threading.Event()
        task_id = call.id
        with self._lock:
            self._pending[task_id] = (event, {
                "tool_name": call.name,
                "arguments": dict(call.arguments or {}),
                "allowed": False,
                "reason": "",
                "resolved": False,
            })

        # 1. 通知人类（飞书 WS 事件 / 飞书 Webhook / CLI stdin）
        channel.send_approval_request(
            task_id, call.name, dict(call.arguments or {})
        )

        # 2. 阻塞等待。Event.wait 带超时（5 分钟）防止永久挂起
        try:
            if not event.wait(timeout=300):
                return False, "[审批超时] 默认拒绝执行"
        finally:
            with self._lock:
                record = self._pending.pop(task_id, None)

        if record is None:
            return False, "[审批异常] 任务记录丢失"
        _event, result = record
        return bool(result["allowed"]), str(result["reason"])

    def resolve(self, task_id: str, allowed: bool, reason: str) -> bool:
        """另一线程（飞书 WS / WebHook / stdin）调用，唤醒挂起的 worker 线程。

        返回是否真的唤醒了一个等待中的任务（False 表示 taskID 不存在或已超时）。
        """
        with self._lock:
            record = self._pending.get(task_id)
            if record is None:
                return False
            _event, result = record
            result["allowed"] = allowed
            result["reason"] = reason
            result["resolved"] = True
            _event.set()
            return True

    def pending_count(self) -> int:
        """当前等待审批的任务数（测试用）。"""
        with self._lock:
            return len(self._pending)


# 全局单例
GlobalApprovalMgr = ApprovalManager()

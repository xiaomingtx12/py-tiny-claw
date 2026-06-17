"""人类通道（HumanChannel）：从 Reporter 抽出来的"人机双向通信"抽象。

为什么独立成 HumanChannel：
- 审批 = 输出"请求" + 等待"回复"，是双向协议
- 之前散在 Reporter 上（base.py 增加 send_approval_request / wait_for_approval_input）
  导致 Reporter 抽象被污染（一个只关心"打印/推送"的类被迫承担"等输入"职责）
- HumanChannel 是独立抽象：CLI / 飞书 / Web 都是不同实现

参考 docs/20-middleware-approval.md。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, TYPE_CHECKING

if TYPE_CHECKING:
    from tiny_claw.schema import ToolCall


class HumanChannel(ABC):
    """人类双向通道：发审批请求 + 等待人类输入。"""

    @abstractmethod
    def send_approval_request(
        self, task_id: str, tool_name: str, arguments: dict[str, Any]
    ) -> None:
        """向人类输出"需要审批"的通知。"""

    @abstractmethod
    def wait_for_approval_input(self, task_id: str) -> tuple[bool, str]:
        """阻塞等待人类输入（approve / reject + taskID）。"""


class StdinHumanChannel(HumanChannel):
    """CLI 模式：往 stderr 打印请求 + 后台线程从 stdin 读 approve/reject。"""

    def __init__(self) -> None:
        import sys
        import threading

        self._stdin_thread_started = False
        self._lock = threading.Lock()
        self._sys = sys

    def send_approval_request(
        self, task_id: str, tool_name: str, arguments: dict[str, Any]
    ) -> None:
        sys = self._sys
        sys.stderr.write(
            f"\n\033[31m[需要审批 TaskID: {task_id}]\033[0m\n"
            f"Agent 试图执行以下动作:\n"
            f"  - 工具: {tool_name}\n"
            f"  - 参数: {arguments}\n\n"
            f"👉 请输入 'approve {task_id}' 放行 或 'reject {task_id}' 拒绝：\n"
        )
        sys.stderr.flush()
        self._ensure_stdin_listener()

    def wait_for_approval_input(self, task_id: str) -> tuple[bool, str]:
        # 实际阻塞由 ApprovalManager.wait_for_approval 的 Event 等待承担
        # stdin 监听线程在 send_approval_request 启动，命中后调 ApprovalManager.resolve
        # 这里只是占位（不被 ApprovalManager 调用）
        return True, "stdin mode: 审批由 ApprovalManager 协调"

    def _ensure_stdin_listener(self) -> None:
        if self._stdin_thread_started:
            return
        with self._lock:
            if self._stdin_thread_started:
                return
            self._stdin_thread_started = True

        import sys
        import threading
        from tiny_claw.human_in_the_loop.approval import GlobalApprovalMgr

        def _loop() -> None:
            try:
                for line in sys.stdin:
                    line = line.strip()
                    if not line:
                        continue
                    parts = line.split(maxsplit=1)
                    if len(parts) != 2:
                        continue
                    cmd, task_id = parts[0].lower(), parts[1].strip()
                    if cmd == "approve":
                        GlobalApprovalMgr.resolve(task_id, True, "人类管理员已批准操作")
                    elif cmd == "reject":
                        GlobalApprovalMgr.resolve(task_id, False, "人类管理员已拒绝操作")
            except Exception:  # noqa: BLE001
                pass

        t = threading.Thread(target=_loop, daemon=True, name="approval-stdin-listener")
        t.start()


# 全局当前激活的 HumanChannel
_current_channel: HumanChannel | None = None


def set_current_human_channel(channel: HumanChannel | None) -> None:
    global _current_channel
    _current_channel = channel


def get_current_human_channel() -> HumanChannel:
    """获取当前激活的 HumanChannel。拿不到就返回 StdinHumanChannel 兜底。"""
    if _current_channel is not None:
        return _current_channel
    return StdinHumanChannel()

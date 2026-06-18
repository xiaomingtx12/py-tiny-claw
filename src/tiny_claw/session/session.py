from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from threading import RLock

from tiny_claw.schema import Message, Role


@dataclass(slots=True)
class Session:
    """代表一次持续的人机交互过程。负责维护该会话的完整历史。"""

    session_id: str
    work_dir: Path
    created_at: datetime = field(default_factory=datetime.now)
    updated_at: datetime = field(default_factory=datetime.now)

    # 成本追踪：该 Session 累计消耗的 Token 与花费
    total_prompt_tokens: int = 0
    total_completion_tokens: int = 0
    total_cost_cny: float = 0.0

    _history: list[Message] = field(default_factory=list)
    _lock: RLock = field(default_factory=RLock)

    def record_usage(self, prompt: int, completion: int, cost: float) -> None:
        """由外部 CostTracker 调用，累加账单。"""
        with self._lock:
            self.total_prompt_tokens += prompt
            self.total_completion_tokens += completion
            self.total_cost_cny += cost

    def append(self, *msgs: Message) -> None:
        """线程安全地向 Session 中追加消息。"""
        with self._lock:
            self._history.extend(msgs)
            self.updated_at = datetime.now()

        # 【持久化预留点】：工业级实现中，在这里将 history 以 JSONL 格式
        # Append 到 work_dir/.claw/sessions/xxx.jsonl 中。
        # self._save_to_disk()

    def get_working_memory(self, limit: int = 6) -> list[Message]:
        """获取短期工作记忆。从后往前截取最近的 limit 条消息。

        关键边界处理：如果截断的第一条消息恰好是一个孤儿 ToolResult
        (即对应的 ToolCall 被截断抛弃了)，必须丢弃这条 ToolResult。
        否则大模型 API 会报 400 Bad Request，因为 API 要求消息必须连续。

        ToolResult 消息的角色可能是 Role.TOOL（修复 2026-06-17 的 Role.USER 协议
        bug 后）或 Role.USER（兼容老 Session 持久化数据），两种 role 都要检测。
        """
        with self._lock:
            total = len(self._history)
            if total <= limit or limit <= 0:
                result = list(self._history)
            else:
                result = list(self._history[total - limit:])

        # 注意：上面的锁已经释放了，这里操作的是 copy，安全
        while len(result) > 0:
            first = result[0]
            # 孤儿工具响应：角色是 USER 或 TOOL 且带 tool_call_id。
            # 兼容 Role.USER 是因为老的 Session 持久化数据可能用旧 role；新代码
            # 全部用 Role.TOOL（见 2026-06-17-tool-message-role bug 修复）。
            if first.tool_call_id is not None and first.role in (Role.USER, Role.TOOL):
                result = result[1:]
            else:
                break

        return result


class SessionManager:
    """全局会话管理器：多用户/多终端隔离。"""

    def __init__(self) -> None:
        self._sessions: dict[str, Session] = {}
        self._lock = RLock()

    def get_or_create(self, session_id: str, work_dir: Path) -> Session:
        """获取或创建一个会话。同 ID 永远返回同一个实例。"""
        with self._lock:
            if session_id in self._sessions:
                return self._sessions[session_id]
            sess = Session(session_id=session_id, work_dir=work_dir)
            self._sessions[session_id] = sess
            return sess


# 全局单例
GlobalSessionMgr = SessionManager()

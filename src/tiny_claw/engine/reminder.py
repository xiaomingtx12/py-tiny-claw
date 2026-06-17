"""System Reminders：基于工具调用指纹的防死循环运行时提醒。

参考 docs/19-system-reminders.md。

核心思路：
- 用 md5(tool_name + sorted_json(arguments)) 作为指纹
- 维护指纹 → 连续失败次数的滑动计数器
- 成功时清空全部计数器
- 失败次数 >= fail_threshold 时返回一条 [SYSTEM REMINDER 警告] 的 User 消息
  （角色必须是 User 以利用近因效应）
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from tiny_claw.schema import Message, Role


def _stable_json(obj: Any) -> str:
    """把 arguments 序列化成稳定字符串。dict 排序、list 不排序（保留原始顺序）。"""
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, default=str)


def generate_fingerprint(tool_name: str, arguments: Any) -> str:
    """生成 (tool_name, arguments) 的唯一指纹。

    使用 md5：足够区分日常工具调用；不用于安全用途，所以不需要换 SHA。
    """
    hasher = hashlib.md5()
    hasher.update(tool_name.encode("utf-8"))
    hasher.update(b"\x00")
    hasher.update(_stable_json(arguments).encode("utf-8"))
    return hasher.hexdigest()


class ReminderInjector:
    """防死循环运行时提醒注入器。"""

    def __init__(self, fail_threshold: int = 3) -> None:
        if fail_threshold <= 0:
            raise ValueError("fail_threshold 必须为正整数")
        self.fail_threshold = fail_threshold
        self._failure_counts: dict[str, int] = {}

    def check_and_inject(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        is_error: bool,
    ) -> Message | None:
        """根据本轮工具执行结果，决定是否要返回一条 User 提醒消息。

        - is_error=False: 清空所有失败计数器，返回 None
        - is_error=True:  对 (tool_name, args) 指纹累加失败次数
          - 累计 < fail_threshold: 仅记录日志，返回 None
          - 累计 >= fail_threshold: 返回带 [SYSTEM REMINDER 警告] 的 User Message
        """
        if not is_error:
            # 成功：走出死胡同，重置全部计数
            if self._failure_counts:
                self._failure_counts.clear()
            return None

        fp = generate_fingerprint(tool_name, arguments)
        self._failure_counts[fp] = self._failure_counts.get(fp, 0) + 1
        fail_count = self._failure_counts[fp]

        if fail_count < self.fail_threshold:
            return None

        # 触发死循环干预：构造一条强力 User 消息，利用近因偏差打断模型
        content = (
            f"[SYSTEM REMINDER 警告]\n"
            f"你似乎陷入了死循环。你刚刚连续 {fail_count} 次使用相同的参数调用了 "
            f"'{tool_name}' 工具，并且都失败了。\n"
            f"请立即停止这种无效的重试！你的注意力被当前的报错过度吸引了。\n"
            f"你需要：\n"
            f"1. 停止猜测参数。跳出当前的局部思维。\n"
            f"2. 彻底改变你的策略。\n"
            f"3. 如果你确实无法通过系统工具解决当前问题，请直接结束任务并向用户"
            f"说明你需要什么人工帮助，而不是继续盲目消耗 API 资源尝试。"
        )
        return Message(role=Role.USER, content=content)

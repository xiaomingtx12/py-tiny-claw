"""飞书人类通道：用交互卡片做审批。

设计要点：
- 复用 tiny_claw.human_in_the_loop.HumanChannel 抽象
- send_approval_request 调 im.v1.message.create 发一张 interactive 卡片，含
  Approve / Reject 两个按钮；按钮 action.value 带 task_id + action 字段
- wait_for_approval_input 实际不被调用（阻塞由 ApprovalManager Event.wait 承担）
- 卡片按钮点击由 FeishuBot 的 _on_card_action 回调分发到
  GlobalApprovalMgr.resolve()，本类不需要直接持有 ApprovalManager

参考 docs/23-feishu-streaming-and-card-approval.md 与 ref_feishu/lark-samples-main/
card_interaction_bot/python/main.py。
"""

from __future__ import annotations

import json
import logging
from typing import Any

import lark_oapi as lark
from lark_oapi.api.im.v1 import CreateMessageRequest, CreateMessageRequestBody

from tiny_claw.human_in_the_loop.human_channel import HumanChannel

logger = logging.getLogger(__name__)


def build_approval_card(task_id: str, tool_name: str, arguments: dict[str, Any]) -> dict:
    """构造一张交互卡片：标题 + 工具信息 + Approve / Reject 按钮。

    按钮 action.value 携带 task_id 和 action 名称；card_action_trigger 回调
    拿到 value 后由 FeishuBot 分发到 ApprovalManager.resolve。
    """
    return {
        "config": {"wide_screen_mode": True},
        "header": {
            "title": {"tag": "plain_text", "content": "⚠️ 需要审批"},
            "template": "orange",
        },
        "elements": [
            {
                "tag": "div",
                "fields": [
                    {
                        "is_short": True,
                        "text": {
                            "tag": "lark_md",
                            "content": f"**任务 ID**\n`{task_id}`",
                        },
                    },
                    {
                        "is_short": True,
                        "text": {
                            "tag": "lark_md",
                            "content": f"**工具**\n`{tool_name}`",
                        },
                    },
                ],
            },
            {
                "tag": "div",
                "text": {
                    "tag": "lark_md",
                    "content": (
                        "**参数**\n```json\n"
                        + json.dumps(arguments, ensure_ascii=False, indent=2)
                        + "\n```"
                    ),
                },
            },
            {
                "tag": "action",
                "actions": [
                    {
                        "tag": "button",
                        "text": {"tag": "plain_text", "content": "✅ Approve"},
                        "type": "primary",
                        "value": {"action": "approve", "task_id": task_id},
                    },
                    {
                        "tag": "button",
                        "text": {"tag": "plain_text", "content": "❌ Reject"},
                        "type": "danger",
                        "value": {"action": "reject", "task_id": task_id},
                    },
                ],
            },
        ],
    }


class FeishuHumanChannel(HumanChannel):
    """飞书人类通道：发交互卡片做审批。"""

    def __init__(self, client: lark.Client, chat_id: str) -> None:
        self._client = client
        self._chat_id = chat_id

    def send_approval_request(
        self, task_id: str, tool_name: str, arguments: dict[str, Any]
    ) -> None:
        card = build_approval_card(task_id, tool_name, arguments)
        content = json.dumps(card, ensure_ascii=False)
        req = (
            CreateMessageRequest.builder()
            .receive_id_type("chat_id")
            .request_body(
                CreateMessageRequestBody.builder()
                .receive_id(self._chat_id)
                .msg_type("interactive")
                .content(content)
                .build()
            )
            .build()
        )
        try:
            response = self._client.im.v1.message.create(req)
            if not response.success():
                logger.warning(
                    "飞书审批卡片发送失败 code=%s msg=%s",
                    response.code,
                    response.msg,
                )
        except Exception:
            logger.exception("飞书审批卡片发送异常")

    def wait_for_approval_input(self, task_id: str) -> tuple[bool, str]:
        # 实际阻塞由 ApprovalManager.wait_for_approval 的 Event.wait 承担
        # 卡片按钮点击 → FeishuBot._on_card_action → resolve()
        return True, "feishu card: 审批由 ApprovalManager 协调"
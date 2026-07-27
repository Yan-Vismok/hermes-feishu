"""Feishu interactive card builders.

Helpers to construct Feishu message cards (interactive JSON) used for richer
agent replies - confirmations, approval prompts, clarification requests.

These are skeletons: the button ``value`` payloads and the engine-side handling
of card action callbacks (``card.action.trigger``) are finalized in M3 (group
chat + @mention + card confirmation). For M1 they are used only as outbound
display payloads via :meth:`FeishuChannel.send_reply(..., card=...)`.

Card schema reference:
https://open.feishu.cn/document/uAjLw4CM/ukTMukTMukTM/feishu-cards/card-json-structure
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

# A button is a (value, label) pair: ``value`` is the string posted back to the
# engine when the button is clicked; ``label`` is what the user sees.
ButtonSpec = tuple[str, str]


def text_card(title: str, content: str) -> dict[str, Any]:
    """Build a minimal Feishu text card (title + markdown body)."""
    return {
        "config": {"wide_screen_mode": True},
        "header": {
            "title": {"tag": "plain_text", "content": title},
        },
        "elements": [
            {"tag": "div", "text": {"tag": "lark_md", "content": content}},
        ],
    }


def _action_row(buttons: Sequence[ButtonSpec]) -> dict[str, Any]:
    """Build an ``action`` element row from ``(value, label)`` button specs."""
    return {
        "tag": "action",
        "actions": [
            {
                "tag": "button",
                "text": {"tag": "plain_text", "content": label},
                "type": _button_type(value),
                "value": {"action": value},
            }
            for value, label in buttons
        ],
    }


def _button_type(value: str) -> str:
    """Pick a Feishu button style from the action value (skeleton heuristic)."""
    if value == "approve":
        return "primary"
    if value in ("reject", "deny", "cancel"):
        return "danger"
    return "default"


def approval_card(
    title: str,
    body: str,
    buttons: Sequence[ButtonSpec] = (("approve", "批准"), ("reject", "驳回")),
) -> dict[str, Any]:
    """Build an approval-prompt card with action buttons (M3 skeleton).

    ``buttons`` defaults to approve / reject. Each button's ``value.action`` is
    the string the engine will receive when the user taps it (handled in M3).
    """
    return {
        "config": {"wide_screen_mode": True},
        "header": {"title": {"tag": "plain_text", "content": title}},
        "elements": [
            {"tag": "div", "text": {"tag": "lark_md", "content": body}},
            _action_row(buttons),
        ],
    }


def confirmation_card(
    title: str,
    *,
    issue_id: str,
    chat_id: str,
    msg_id: str = "",
    correlation_id: str = "",
    message: str | None = None,
    summary: str | None = None,
) -> dict[str, Any]:
    """Build a confirm/reject card tied to a Multica issue."""
    correlation_id = correlation_id or msg_id
    context = {
        "issue_id": issue_id,
        "chat_id": chat_id,
        "msg_id": msg_id,
        "correlation_id": correlation_id,
    }
    elements: list[dict[str, Any]] = []
    if message:
        elements.append({"tag": "div", "text": {"tag": "lark_md", "content": message}})
    if summary:
        elements.append({"tag": "note", "elements": [{"tag": "plain_text", "content": summary}]})
    elements.append(
        {
            "tag": "action",
            "actions": [
                {
                    "tag": "button",
                    "text": {"tag": "plain_text", "content": "Confirm"},
                    "type": "primary",
                    "value": {**context, "action": "confirm"},
                },
                {
                    "tag": "button",
                    "text": {"tag": "plain_text", "content": "Reject"},
                    "type": "danger",
                    "value": {**context, "action": "reject"},
                },
            ],
        }
    )
    return {
        "config": {"wide_screen_mode": True},
        "header": {"title": {"tag": "plain_text", "content": title}},
        "elements": elements,
    }


def clarify_card(title: str, body: str, hint: str = "请直接回复补充信息") -> dict[str, Any]:
    """Build a clarification-request card (M3 skeleton).

    Used when an agent needs more detail from the user. M1/M3 send it as a
    display card; a future revision may add an input box once the engine wires
    ``card.action.trigger`` callbacks.
    """
    return {
        "config": {"wide_screen_mode": True},
        "header": {"title": {"tag": "plain_text", "content": title}},
        "elements": [
            {"tag": "div", "text": {"tag": "lark_md", "content": body}},
            {
                "tag": "note",
                "elements": [{"tag": "plain_text", "content": hint}],
            },
        ],
    }

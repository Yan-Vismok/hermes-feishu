"""Feishu interactive card builders.

Helpers that construct Feishu message cards (interactive JSON) used for richer
agent replies. Every builder returns a plain ``dict`` payload that
:meth:`FeishuChannel.send_reply` ships with ``msg_type="interactive"``.

The card schemas here are skeletons: the buttons carry ``value`` payloads the
engine will decode in M3 once the card-action callback path (Feishu's
``card.action.trigger`` event) is wired. For now they render as valid
interactive cards and exercise the send path end to end.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any


def _button(
    text: str,
    value: dict[str, Any],
    *,
    btn_type: str = "default",
) -> dict[str, Any]:
    """Build a single Feishu card button element."""
    return {
        "tag": "button",
        "text": {"tag": "plain_text", "content": text},
        "type": btn_type,
        "value": value,
    }


def _div(content: str) -> dict[str, Any]:
    """Build a markdown ``div`` element."""
    return {"tag": "div", "text": {"tag": "lark_md", "content": content}}


def _action(actions: list[dict[str, Any]]) -> dict[str, Any]:
    """Wrap button elements in an ``action`` container."""
    return {"tag": "action", "actions": actions}


def _card(
    title: str,
    elements: list[dict[str, Any]],
    *,
    template: str = "blue",
) -> dict[str, Any]:
    """Assemble a card payload with the given header template and elements."""
    return {
        "config": {"wide_screen_mode": True},
        "header": {
            "title": {"tag": "plain_text", "content": title},
            "template": template,
        },
        "elements": elements,
    }


def text_card(title: str, content: str) -> dict[str, Any]:
    """Build a minimal Feishu text card payload."""
    return _card(title, [_div(content)])


def approval_card(
    title: str,
    content: str,
    *,
    ref: str = "",
    approve_label: str = "Approve",
    reject_label: str = "Reject",
) -> dict[str, Any]:
    """Build an approval card with Approve / Reject buttons (M3 skeleton).

    ``ref`` is echoed in each button's ``value`` so the M3 card-action handler
    can correlate a click back to the originating request.
    """
    elements = [
        _div(content),
        _action(
            [
                _button(approve_label, {"action": "approve", "ref": ref}, btn_type="primary"),
                _button(reject_label, {"action": "reject", "ref": ref}, btn_type="danger"),
            ]
        ),
    ]
    return _card(title, elements, template="green")


def clarify_card(
    title: str,
    content: str,
    options: Sequence[str],
    *,
    ref: str = "",
) -> dict[str, Any]:
    """Build a clarification card with one button per option (M3 skeleton).

    Lets the agent offer canned follow-up choices; the chosen option is
    returned through the button ``value`` once M3 decodes card actions.
    """
    actions = [_button(opt, {"action": "clarify", "ref": ref, "choice": opt}) for opt in options]
    elements = [_div(content), _action(actions)]
    return _card(title, elements, template="orange")

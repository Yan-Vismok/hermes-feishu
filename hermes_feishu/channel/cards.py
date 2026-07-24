"""Feishu interactive card builders.

Helpers to construct Feishu message cards (interactive JSON) used for richer
agent replies. Card schemas are finalized with the Feishu adapter in M1-B.
"""

from __future__ import annotations

from typing import Any


def text_card(title: str, content: str) -> dict[str, Any]:
    """Build a minimal Feishu text card payload (scaffold).

    The full card schema (buttons, markdown, multi-column) is added in M1-B.
    """
    return {
        "config": {"wide_screen_mode": True},
        "header": {
            "title": {"tag": "plain_text", "content": title},
        },
        "elements": [
            {"tag": "div", "text": {"tag": "lark_md", "content": content}},
        ],
    }
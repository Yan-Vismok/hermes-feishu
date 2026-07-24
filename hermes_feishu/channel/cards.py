"""飞书交互卡片构建。

把 Multica agent 的输出封装为飞书交互卡片。M1-B 填充实现。
"""
from __future__ import annotations

from typing import Any


def build_text_card(text: str) -> dict[str, Any]:
    """构建纯文本飞书卡片（M1-B 实现完整版式）。"""
    raise NotImplementedError("卡片构建在 M1-B 实现")

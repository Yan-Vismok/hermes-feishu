"""Multica backend。

通过 ``multica`` CLI/daemon 与 Multica agent runtime 桥接，把飞书侧消息投递给
Multica agent 并回收结果。M1-C 填充实现。
"""
from __future__ import annotations

from typing import Any

from .base import BaseBackend


class MulticaBackend(BaseBackend):
    """Multica 桥接后端（M1-C 实现）。"""

    async def send(self, agent_id: str, message: Any) -> Any:
        raise NotImplementedError("MulticaBackend 在 M1-C 实现")

"""飞书通道适配。

基于 lark-oapi 实现飞书机器人的消息收发与事件回调。M1-B 填充实现。
"""
from __future__ import annotations

from typing import Any

from .base import BaseChannel


class FeishuChannel(BaseChannel):
    """飞书机器人通道（M1-B 实现）。"""

    async def start(self) -> None:
        raise NotImplementedError("FeishuChannel 在 M1-B 实现")

    async def stop(self) -> None:
        raise NotImplementedError("FeishuChannel 在 M1-B 实现")

    async def send(self, target: str, message: Any) -> None:
        raise NotImplementedError("FeishuChannel 在 M1-B 实现")

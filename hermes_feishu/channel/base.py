"""Channel 抽象基类。

定义消息收发的统一接口；具体实现见 :mod:`hermes_feishu.channel.feishu`。
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any


class BaseChannel(ABC):
    """消息通道抽象基类。"""

    @abstractmethod
    async def start(self) -> None:
        """启动通道，开始接收/发送消息。"""

    @abstractmethod
    async def stop(self) -> None:
        """停止通道。"""

    @abstractmethod
    async def send(self, target: str, message: Any) -> None:
        """向目标 target 发送消息 message。"""

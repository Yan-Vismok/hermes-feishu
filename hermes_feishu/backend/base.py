"""Backend 抽象基类。

定义与下游 agent runtime 交互的统一接口；具体实现见
:mod:`hermes_feishu.backend.multica`。
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any


class BaseBackend(ABC):
    """下游 agent runtime 抽象基类。"""

    @abstractmethod
    async def send(self, agent_id: str, message: Any) -> Any:
        """向指定 agent 发送消息，返回 agent 的响应。"""

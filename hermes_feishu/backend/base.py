"""Backend base interface.

Defines the contract every backend adapter (Multica, etc.) must implement.
"""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod

logger = logging.getLogger(__name__)


class Backend(ABC):
    """Abstract agent backend."""

    name: str = "backend"

    @abstractmethod
    async def send_message(self, agent_id: str, text: str) -> str:
        """Send a message to an agent; return a conversation/run id."""

    @abstractmethod
    async def poll_reply(self, agent_id: str) -> str | None:
        """Poll for an agent reply; return text or None."""


class NullBackend(Backend):
    """No-op backend used while the Multica adapter is pending (M1-C)."""

    name = "null"

    async def send_message(self, agent_id: str, text: str) -> str:
        logger.info("NullBackend.send_message(agent=%s)", agent_id)
        return ""

    async def poll_reply(self, agent_id: str) -> str | None:
        return None
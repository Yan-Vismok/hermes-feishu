"""Channel base interface.

Defines the contract every channel adapter (Feishu, etc.) must implement.
Concrete adapters live in sibling modules.
"""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod

logger = logging.getLogger(__name__)


class Channel(ABC):
    """Abstract bidirectional message channel."""

    name: str = "channel"

    @abstractmethod
    async def start(self) -> None:
        """Begin receiving inbound messages."""

    @abstractmethod
    async def stop(self) -> None:
        """Stop receiving and release resources."""

    @abstractmethod
    async def send(self, chat_id: str, text: str) -> None:
        """Send a text message to a chat."""


class NullChannel(Channel):
    """No-op channel used while real adapters are pending (M1-B)."""

    name = "null"

    async def start(self) -> None:
        logger.info("NullChannel.start()")

    async def stop(self) -> None:
        logger.info("NullChannel.stop()")

    async def send(self, chat_id: str, text: str) -> None:
        logger.info("NullChannel.send(chat=%s): %s", chat_id, text)
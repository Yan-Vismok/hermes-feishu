"""Channel base interface.

Defines the contract every channel adapter (Feishu, WeChat, Slack, ...) must
implement. The bridge engine talks to channels only through this interface, so
it never needs to know which concrete transport it is driving - adding a new
channel is "implement :class:`Channel` and plug it in".

Concrete adapters live in sibling modules (e.g. :mod:`feishu`).
"""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from typing import Any

logger = logging.getLogger(__name__)

#: Inbound message handler signature. Invoked as
#: ``await handler(chat_id, msg_id, text, sender_id)`` for every inbound message.
MessageHandler = Callable[[str, str, str, str], Awaitable[None]]


class Channel(ABC):
    """Abstract bidirectional message channel.

    A channel is the universal plug point between the bridge engine and a
    concrete transport. Implementations receive inbound messages (via
    :meth:`on_message`) and send outbound replies (via :meth:`send_reply`).
    """

    name: str = "channel"

    @abstractmethod
    async def start(self) -> None:
        """Begin receiving inbound messages."""

    @abstractmethod
    async def on_message(self, handler: MessageHandler) -> None:
        """Register a callback for inbound messages.

        The handler is awaited as
        ``await handler(chat_id, msg_id, text, sender_id)`` for each received
        message. Registering a new handler replaces the previous one.
        """

    @abstractmethod
    async def send_reply(
        self,
        chat_id: str,
        text: str,
        card: dict[str, Any] | None = None,
    ) -> None:
        """Send a reply to a chat.

        When ``card`` is given it is sent as an interactive card payload;
        otherwise ``text`` is sent as a plain text message.
        """

    @abstractmethod
    async def stop(self) -> None:
        """Stop receiving and release resources."""


class NullChannel(Channel):
    """No-op channel used while real adapters are pending or in tests."""

    name = "null"

    def __init__(self) -> None:
        self._handler: MessageHandler | None = None

    async def start(self) -> None:
        logger.info("NullChannel.start()")

    async def on_message(self, handler: MessageHandler) -> None:
        logger.info("NullChannel.on_message() handler registered")
        self._handler = handler

    async def send_reply(
        self,
        chat_id: str,
        text: str,
        card: dict[str, Any] | None = None,
    ) -> None:
        logger.info("NullChannel.send_reply(chat=%s, card=%s): %s", chat_id, bool(card), text)

    async def stop(self) -> None:
        logger.info("NullChannel.stop()")

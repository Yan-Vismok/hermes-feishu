"""Channel base interface.

Defines the contract every channel adapter (Feishu, and future Slack / WeCom /
etc.) must implement so the engine stays transport-agnostic. Concrete adapters
live in sibling modules.
"""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)

# An inbound message handler receives ``(chat_id, msg_id, text, sender_id)``.
# It may be a plain function or a coroutine function; coroutine results are
# scheduled on the channel's event loop by the adapter.
MessageHandler = Callable[[str, str, str, str], Awaitable[None] | None]


@dataclass(frozen=True)
class CardAction:
    """Transport-neutral interactive-card callback."""

    action: str
    issue_id: str
    chat_id: str = ""
    msg_id: str = ""
    correlation_id: str = ""
    event_id: str = ""
    operator_id: str = ""


CardActionHandler = Callable[[CardAction], Awaitable[None] | None]


@dataclass
class Mention:
    """A single @mention in a group chat message.

    Fields are extracted from the transport's mention representation so the
    engine never depends on lark-oapi raw structures.
    """

    key: str = ""
    """Mention placeholder key, e.g. ``@_user_1`` (used to locate it in the text)."""

    name: str = ""
    """Display name of the mentioned user or bot."""

    id: str = ""
    """User/bot ID (open_id for users, app_id for bots)."""

    id_type: str = ""
    """ID type: ``open_id`` for users, ``app_id`` for bots."""


@dataclass
class ChatMessage:
    """Rich representation of an inbound chat message with group context.

    Provides transport-agnostic parsed message data so the engine stays
    independent of lark-oapi or other SDK raw structures.

    For private (p2p) messages, ``chat_type`` is ``"p2p"`` and mentions are
    empty. For group messages, ``chat_type`` is ``"group"``, ``mentions`` lists
    every @mention in the message, and ``is_mentioned`` is ``True`` when the
    current bot is @mentioned. ``clean_text`` strips the bot's @mention prefix
    so downstream handlers get the user's actual message.
    """

    chat_id: str = ""
    msg_id: str = ""
    text: str = ""
    """Original text with @mention placeholders (if any)."""
    sender_id: str = ""
    chat_type: str = "p2p"
    """``"p2p"`` for private chat, ``"group"`` for group chat."""
    mentions: list[Mention] = field(default_factory=list)
    is_mentioned: bool = False
    """``True`` when the current bot is @mentioned (group chat only)."""
    clean_text: str = ""
    """User text with bot @mention prefix stripped."""


class ChannelError(RuntimeError):
    """Raised by :meth:`Channel.send_reply` when delivery fails.

    Surfacing send failures (instead of only logging them) lets the engine
    retry delivery and avoid consuming/losing a reply when the channel is
    temporarily unavailable.
    """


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
    async def on_message(self, handler: MessageHandler) -> None:
        """Register an inbound-message callback.

        ``handler`` is invoked for each received message with the tuple
        ``(chat_id, msg_id, text, sender_id)``. It may be a regular function or
        a coroutine function; coroutine results are awaited on the channel's
        event loop.
        """

    async def on_card_action(self, handler: CardActionHandler) -> None:
        """Register an interactive-card callback handler."""
        logger.debug("%s does not support card callbacks", self.name)

    @abstractmethod
    async def send_reply(
        self,
        chat_id: str,
        text: str,
        card: dict[str, Any] | None = None,
    ) -> None:
        """Send a text reply, or an interactive card when ``card`` is given.

        Raises :class:`ChannelError` when the channel rejects the message, so
        the engine can retry instead of silently dropping it.
        """


class NullChannel(Channel):
    """No-op channel used for tests and dry runs."""

    name = "null"

    def __init__(self) -> None:
        self._handler: MessageHandler | None = None
        self._card_action_handler: CardActionHandler | None = None

    async def start(self) -> None:
        logger.info("NullChannel.start()")

    async def stop(self) -> None:
        logger.info("NullChannel.stop()")

    async def on_message(self, handler: MessageHandler) -> None:
        self._handler = handler

    async def on_card_action(self, handler: CardActionHandler) -> None:
        self._card_action_handler = handler

    async def send_reply(
        self,
        chat_id: str,
        text: str,
        card: dict[str, Any] | None = None,
    ) -> None:
        logger.info("NullChannel.send_reply(chat=%s, card=%s): %s", chat_id, bool(card), text)

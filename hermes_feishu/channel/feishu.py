"""Feishu (Lark) channel adapter.

Wraps the Feishu bot SDK (lark-oapi) to receive inbound events and send
outbound messages. The full implementation arrives in M1-B; this module provides
the scaffold class wired to the :class:`Channel` interface.
"""

from __future__ import annotations

import logging

from .base import Channel

logger = logging.getLogger(__name__)


class FeishuChannel(Channel):
    """Feishu bot channel adapter (scaffold)."""

    name = "feishu"

    def __init__(self, app_id: str, app_secret: str) -> None:
        self.app_id = app_id
        self.app_secret = app_secret
        self._client = None  # lark-oapi client wired in M1-B

    async def start(self) -> None:
        logger.info("FeishuChannel.start() app_id=%s (M1-B)", self.app_id or "(unset)")

    async def stop(self) -> None:
        logger.info("FeishuChannel.stop()")

    async def send(self, chat_id: str, text: str) -> None:
        logger.info("FeishuChannel.send(chat=%s) (M1-B)", chat_id)
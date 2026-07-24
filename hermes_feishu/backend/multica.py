"""Multica backend adapter.

Drives the Multica CLI (``multica issue`` / comments) to send user messages to
an agent and retrieve the agent's reply. The implementation arrives in M1-C;
this module provides the scaffold class wired to the :class:`Backend` interface.
"""

from __future__ import annotations

import logging
import shutil

from .base import Backend

logger = logging.getLogger(__name__)


class MulticaBackend(Backend):
    """Multica CLI backend adapter (scaffold)."""

    name = "multica"

    def __init__(self, multica_bin: str = "multica") -> None:
        self.multica_bin = multica_bin

    def is_available(self) -> bool:
        """Return True when the Multica CLI is on PATH."""
        return shutil.which(self.multica_bin) is not None

    async def send_message(self, agent_id: str, text: str) -> str:
        logger.info("MulticaBackend.send_message(agent=%s) (M1-C)", agent_id)
        return ""

    async def poll_reply(self, agent_id: str) -> str | None:
        logger.info("MulticaBackend.poll_reply(agent=%s) (M1-C)", agent_id)
        return None
"""Bridge engine.

The engine wires channels (Feishu) to backends (Multica) and drives the
message loop. The implementation arrives in M1-C; this module provides the
scaffold class so other modules can reference it.
"""

from __future__ import annotations

import logging
from typing import Optional

from .config import Settings
from .router import Router

logger = logging.getLogger(__name__)


class Engine:
    """Core message-processing engine (scaffold)."""

    def __init__(self, settings: Settings, router: Optional[Router] = None) -> None:
        self.settings = settings
        self.router = router or Router()

    async def start(self) -> None:
        """Start the engine. Wired up in M1-C."""
        logger.info("Engine.start() called (not yet implemented - M1-C)")
        logger.info("Loaded %d agent route(s).", len(self.router.routes()))

    async def stop(self) -> None:
        """Stop the engine. Wired up in M1-C."""
        logger.info("Engine.stop() called (not yet implemented - M1-C)")
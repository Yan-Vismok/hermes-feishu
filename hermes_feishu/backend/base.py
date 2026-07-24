"""Backend base interface.

Defines the contract every backend adapter (Multica, and future agent
platforms) must implement so the engine stays backend-agnostic. Concrete
adapters live in sibling modules.
"""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod

logger = logging.getLogger(__name__)


class Backend(ABC):
    """Abstract agent backend.

    A backend sends a user message to an agent (creating a unit of work) and
    later retrieves the agent's reply. Implementations drive a specific agent
    platform (e.g. the Multica CLI).
    """

    name: str = "backend"

    @abstractmethod
    async def trigger_agent(self, agent_id: str, text: str) -> str:
        """Send ``text`` to ``agent_id``; return the created work item id.

        For the Multica backend this creates an issue assigned to the agent and
        returns the issue id.
        """

    @abstractmethod
    async def await_reply(self, issue_id: str, since: str | None = None) -> str | None:
        """Return the latest agent reply for ``issue_id`` after ``since``.

        ``since`` is an RFC3339 timestamp cursor; replies at or before it are
        skipped so repeated polls do not re-deliver the same reply. Returns
        ``None`` when no new reply is available.
        """


class NullBackend(Backend):
    """No-op backend used for tests and dry runs."""

    name = "null"

    async def trigger_agent(self, agent_id: str, text: str) -> str:
        logger.info("NullBackend.trigger_agent(agent=%s)", agent_id)
        return ""

    async def await_reply(self, issue_id: str, since: str | None = None) -> str | None:
        return None

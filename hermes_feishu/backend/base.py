"""Backend base interface.

Defines the contract every backend adapter (Multica, etc.) must implement so
the engine stays agent-platform-agnostic - swapping to a different agent
platform only requires a new implementation here.
"""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod

logger = logging.getLogger(__name__)


class Backend(ABC):
    """Abstract agent backend.

    A backend is the system the bridge talks to on the agent side. The bridge
    forwards a user message to an agent (creating a unit of work) and later
    retrieves the agent's reply.
    """

    name: str = "backend"

    @abstractmethod
    async def trigger_agent(self, agent_id: str, text: str) -> str:
        """Forward ``text`` to ``agent_id``; return the created work-item id.

        For the Multica backend this creates an issue assigned to the agent and
        returns the issue id.
        """

    @abstractmethod
    async def await_reply(self, issue_id: str, since: str | None = None) -> str | None:
        """Poll for the agent's reply to ``issue_id``.

        Returns the reply text if a new agent reply is available since ``since``
        (an RFC3339 timestamp cursor), otherwise ``None``. Implementations advance
        an internal cursor so repeated polls do not re-return the same reply.
        """

    def get_cursor(self, issue_id: str) -> str | None:
        """Return the backend's current poll cursor for ``issue_id`` (or None).

        Optional hook letting the engine persist the cursor for durability across
        restarts. Backends that do not track a cursor may leave this default.
        """
        return None


class NullBackend(Backend):
    """No-op backend used for tests and dry runs."""

    name = "null"

    async def trigger_agent(self, agent_id: str, text: str) -> str:
        logger.info("NullBackend.trigger_agent(agent=%s)", agent_id)
        return ""

    async def await_reply(self, issue_id: str, since: str | None = None) -> str | None:
        return None

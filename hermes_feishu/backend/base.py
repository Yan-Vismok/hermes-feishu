"""Backend base interface.

Defines the contract every backend adapter (Multica, and future agent
platforms) must implement so the engine stays backend-agnostic. Concrete
adapters live in sibling modules.
"""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Reply:
    """An agent reply fetched from the backend.

    Carries the comment ``id`` (authoritative dedup handle - the engine stores
    it so the same reply is never re-delivered), the ``content`` to send back
    to the user, and the server ``created_at`` timestamp (informational / for
    future ``--since`` query-window optimization; NOT used for dedup).
    """

    content: str
    comment_id: str = ""
    created_at: str | None = None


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
    async def await_reply(
        self,
        issue_id: str,
        *,
        since: str | None = None,
        skip_comment_id: str | None = None,
    ) -> Reply | None:
        """Return the latest agent reply for ``issue_id``, or ``None``.

        ``since`` is an optional RFC3339 timestamp used only to narrow the
        server-side query window (an optimization); it is NOT used to filter
        replies client-side, because a timestamp cursor is fragile under
        same-second replies and local/server clock skew.

        ``skip_comment_id`` is the authoritative dedup handle: when set, the
        comment with that id is treated as already delivered and excluded.
        Dedup is by comment id, never by timestamp.
        """


class NullBackend(Backend):
    """No-op backend used for tests and dry runs."""

    name = "null"

    async def trigger_agent(self, agent_id: str, text: str) -> str:
        logger.info("NullBackend.trigger_agent(agent=%s)", agent_id)
        return ""

    async def await_reply(
        self,
        issue_id: str,
        *,
        since: str | None = None,
        skip_comment_id: str | None = None,
    ) -> Reply | None:
        return None

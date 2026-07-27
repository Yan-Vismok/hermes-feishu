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


@dataclass
class TriggerResult:
    """Outcome of :meth:`Backend.trigger_agent`.

    Carries the created work-item id and its **server-side** creation timestamp
    so the engine can seed the reply cursor with server time rather than the
    local clock. Using server time for the cursor is what prevents the
    seconds-precision / clock-skew reply loss documented as defect 1: the
    agent's reply (also server-timestamped) is then always strictly after the
    cursor, so the strict ``<=`` dedup filter never skips it.
    """

    issue_id: str
    created_at: str | None = None


@dataclass
class Reply:
    """A single agent reply paired with its **server-side** creation timestamp.

    The engine advances the per-issue cursor to ``created_at`` after a reply is
    delivered, so subsequent polls do not re-deliver it (server time, no clock
    skew).
    """

    content: str
    created_at: str | None = None


class Backend(ABC):
    """Abstract agent backend.

    A backend sends a user message to an agent (creating a unit of work) and
    later retrieves the agent's reply. Implementations drive a specific agent
    platform (e.g. the Multica CLI).
    """

    name: str = "backend"

    @abstractmethod
    async def trigger_agent(self, agent_id: str, text: str) -> TriggerResult:
        """Send ``text`` to ``agent_id``; return the created work item.

        For the Multica backend this creates an issue assigned to the agent.
        The returned :class:`TriggerResult` carries the issue id and its
        server-side ``created_at`` (when the platform provides it) so the
        engine can seed the reply cursor with server time.
        """

    @abstractmethod
    async def await_reply(self, issue_id: str, since: str | None = None) -> Reply | None:
        """Return the latest agent reply for ``issue_id`` after ``since``.

        ``since`` is an RFC3339 timestamp cursor; replies at or before it are
        skipped so repeated polls do not re-deliver the same reply. Returns
        ``None`` when no new reply is available. The returned :class:`Reply`
        carries the reply's server-side ``created_at`` so the engine can
        advance the cursor to it.
        """

    async def append_comment(self, issue_id: str, content: str) -> None:
        """Append a user interaction result to an existing work item."""
        raise NotImplementedError(f"{self.name} does not support comments")


class NullBackend(Backend):
    """No-op backend used for tests and dry runs."""

    name = "null"

    async def trigger_agent(self, agent_id: str, text: str) -> TriggerResult:
        logger.info("NullBackend.trigger_agent(agent=%s)", agent_id)
        return TriggerResult(issue_id="")

    async def await_reply(self, issue_id: str, since: str | None = None) -> Reply | None:
        return None

    async def append_comment(self, issue_id: str, content: str) -> None:
        logger.info("NullBackend.append_comment(issue=%s)", issue_id)

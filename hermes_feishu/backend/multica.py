"""Multica backend adapter.

Drives the Multica CLI (``multica issue create`` + ``multica issue comment
list``) to forward user messages to an agent and retrieve the agent's reply.
All subprocess invocations go through :class:`~hermes_feishu.multica_cli.MulticaCLI`
so subprocess / JSON / error handling stays centralized rather than scattered.

Polling model: ``trigger_agent`` records the new issue's ``created_at`` as the
initial cursor and remembers which agent owns it. ``await_reply`` lists comments
created after the cursor, keeps only the assigned agent's unseen comments,
returns the latest one, and advances the cursor (timestamp + seen-id set) so the
same reply is never returned twice.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from pathlib import Path

from ..multica_cli import MulticaCLI, MulticaCLIError, extract_issue_id
from .base import Backend

logger = logging.getLogger(__name__)


class MulticaBackend(Backend):
    """Multica CLI backend adapter."""

    name = "multica"

    def __init__(
        self,
        cli: MulticaCLI | None = None,
        *,
        multica_bin: str = "multica",
        tmp_dir: str | Path | None = None,
    ) -> None:
        self._cli = cli or MulticaCLI(multica_bin)
        # Temp description files must live inside the working directory so the
        # multica CLI accepts --description-file (it rejects paths outside CWD
        # unless --allow-external-file is set).
        self._tmp_dir = Path(tmp_dir) if tmp_dir is not None else Path.cwd() / ".hermes_tmp"
        # issue_id -> assigned agent_id (so we filter the right reply author).
        self._issue_agents: dict[str, str] = {}
        # issue_id -> last-seen comment RFC3339 timestamp (poll cursor).
        self._cursors: dict[str, str] = {}
        # issue_id -> set of seen comment ids (dedup beyond timestamp resolution).
        self._seen: dict[str, set[str]] = {}

    def is_available(self) -> bool:
        """Return True when the Multica CLI is on PATH."""
        return self._cli.is_available()

    async def trigger_agent(self, agent_id: str, text: str) -> str:
        title = _summarize(text)
        desc_path = self._write_description(text)
        try:
            data = await asyncio.to_thread(
                self._cli.create_issue,
                assignee_id=agent_id,
                title=title,
                description_file=str(desc_path),
            )
        finally:
            try:
                desc_path.unlink(missing_ok=True)
            except OSError:
                logger.debug("could not remove temp description file %s", desc_path, exc_info=True)

        issue_id = extract_issue_id(data)
        created_at = str(data.get("created_at") or "")
        self._issue_agents[issue_id] = agent_id
        self._seen.setdefault(issue_id, set())
        if created_at:
            self._cursors[issue_id] = created_at
        logger.info("MulticaBackend: triggered agent=%s -> issue=%s", agent_id, issue_id)
        return issue_id

    async def await_reply(self, issue_id: str, since: str | None = None) -> str | None:
        effective_since = self._cursors.get(issue_id) or since
        try:
            comments = await asyncio.to_thread(
                self._cli.list_comments, issue_id=issue_id, since=effective_since
            )
        except MulticaCLIError:
            logger.exception("MulticaBackend: comment list failed for issue=%s", issue_id)
            raise

        agent_id = self._issue_agents.get(issue_id)
        seen = self._seen.setdefault(issue_id, set())
        candidates = [
            c
            for c in comments
            if c.author_type == "agent"
            and c.id
            and c.id not in seen
            and (agent_id is None or c.author_id == agent_id)
        ]
        if not candidates:
            return None
        # Newest first by (created_at, id); return the latest unseen reply.
        candidates.sort(key=lambda c: (c.created_at, c.id))
        latest = candidates[-1]
        seen.update(c.id for c in candidates)
        if latest.created_at:
            self._cursors[issue_id] = latest.created_at
        logger.info(
            "MulticaBackend: reply for issue=%s from agent=%s (%d new)",
            issue_id,
            latest.author_id,
            len(candidates),
        )
        return latest.content

    def get_cursor(self, issue_id: str) -> str | None:
        """Return the current poll cursor for ``issue_id`` (for persistence)."""
        return self._cursors.get(issue_id)

    def _write_description(self, text: str) -> Path:
        self._tmp_dir.mkdir(parents=True, exist_ok=True)
        path = self._tmp_dir / f"msg_{uuid.uuid4().hex}.md"
        path.write_text(text, encoding="utf-8")
        return path


def _summarize(text: str, limit: int = 60) -> str:
    """Build a short single-line issue title from the user message."""
    flat = " ".join(text.split())
    if not flat:
        return "(empty message)"
    if len(flat) <= limit:
        return flat
    return flat[:limit].rstrip() + "…"

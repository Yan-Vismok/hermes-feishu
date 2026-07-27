"""Multica backend adapter.

Drives the Multica CLI via :class:`~hermes_feishu.cli.MulticaCli` to send user
messages to an agent (``multica issue create``) and retrieve the agent's reply
(``multica issue comment list``). Credentials are not handled here - the CLI
reuses the machine's already-logged-in Multica session (``multica login``).
"""

from __future__ import annotations

import asyncio
import logging
import shutil
import uuid
from datetime import datetime
from pathlib import Path

from ..cli import CreatedIssue, MulticaCli
from .base import Backend, Reply, TriggerResult

logger = logging.getLogger(__name__)


def _parse_ts(value: str | None) -> datetime | None:
    """Parse an RFC3339 timestamp (Python 3.11+ ``fromisoformat`` handles ``Z``)."""
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


class MulticaBackend(Backend):
    """Multica CLI backend adapter."""

    name = "multica"

    def __init__(
        self,
        cli: MulticaCli,
        state_dir: str | Path,
        *,
        title_max: int = 60,
    ) -> None:
        self.cli = cli
        self.state_dir = Path(state_dir)
        self.title_max = title_max

    def is_available(self) -> bool:
        """Return True when the Multica CLI is on PATH."""
        return shutil.which(self.cli.bin) is not None

    async def trigger_agent(self, agent_id: str, text: str) -> TriggerResult:
        """Create an issue assigned to the agent; return the issue id + created_at.

        The user message is written to a temp file under ``state_dir`` (inside
        the workdir, so the Multica CLI accepts the ``--description-file``
        path) and removed after the call.
        """
        self.state_dir.mkdir(parents=True, exist_ok=True)
        desc_file = self.state_dir / f"trigger_{uuid.uuid4().hex}.txt"
        desc_file.write_text(text, encoding="utf-8")
        title = self._title_from(text)
        try:
            created: CreatedIssue = await asyncio.to_thread(
                self.cli.create_issue,
                assignee_id=agent_id,
                title=title,
                description_file=str(desc_file),
                status="todo",
            )
        finally:
            try:
                desc_file.unlink()
            except OSError:
                logger.debug("MulticaBackend: could not remove %s", desc_file, exc_info=True)
        logger.info(
            "MulticaBackend: triggered agent=%s -> issue=%s (created_at=%s)",
            agent_id,
            created.id,
            created.created_at,
        )
        return TriggerResult(issue_id=created.id, created_at=created.created_at)

    async def await_reply(self, issue_id: str, since: str | None = None) -> Reply | None:
        """Return the latest agent-authored reply after ``since``, or None."""
        comments = await asyncio.to_thread(self.cli.list_comments, issue_id, since=since)
        since_ts = _parse_ts(since) if since else None

        best: dict | None = None
        best_ts: datetime | None = None
        for c in comments:
            if not isinstance(c, dict):
                continue
            if c.get("author_type") != "agent":
                continue
            cts = _parse_ts(c.get("created_at"))
            if cts is None:
                continue
            if since_ts is not None and cts <= since_ts:
                continue
            if best_ts is None or cts > best_ts:
                best_ts, best = cts, c

        if best is None:
            return None
        return Reply(content=best.get("content") or "", created_at=best.get("created_at"))

    async def append_comment(self, issue_id: str, content: str) -> None:
        """Append a card result without exposing it on the command line."""
        self.state_dir.mkdir(parents=True, exist_ok=True)
        content_file = self.state_dir / f"comment_{uuid.uuid4().hex}.md"
        content_file.write_text(content, encoding="utf-8")
        try:
            await asyncio.to_thread(self.cli.add_comment, issue_id, content_file=str(content_file))
        finally:
            try:
                content_file.unlink()
            except OSError:
                logger.debug("MulticaBackend: could not remove %s", content_file, exc_info=True)

    def _title_from(self, text: str) -> str:
        """Derive a short issue title from the user message."""
        first = (text or "").strip().splitlines()[0] if (text or "").strip() else ""
        title = first[: self.title_max]
        return title or "Feishu message"

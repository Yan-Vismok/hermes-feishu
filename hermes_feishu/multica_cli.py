"""Multica CLI wrapper.

Centralizes every ``multica`` subprocess invocation the bridge makes (issue
create + comment list) so subprocess / JSON parsing / error handling lives in
one place instead of being scattered across the backend. The bridge reuses the
host's already-logged-in ``multica`` credentials - no tokens are passed here.

The :class:`MulticaCLI` runner is injectable, so tests can drive the backend
without spawning a real process.
"""

from __future__ import annotations

import json
import logging
import shutil
import subprocess
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)


class MulticaCLIError(RuntimeError):
    """Raised when a ``multica`` CLI call fails or returns unexpected output."""


@dataclass(frozen=True)
class Comment:
    """A single Multica issue comment (subset of fields the bridge uses)."""

    id: str
    issue_id: str
    author_id: str
    author_type: str
    content: str
    created_at: str
    parent_id: str | None


# A runner executes a multica argv and returns stdout (text). Raising
# MulticaCLIError surfaces a failure to the caller.
Runner = Callable[[Sequence[str]], str]


def default_runner(argv: Sequence[str]) -> str:
    """Run ``multica`` synchronously and return stdout.

    Raises :class:`MulticaCLIError` on a missing executable or non-zero exit.
    """
    try:
        proc = subprocess.run(
            list(argv),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except FileNotFoundError as exc:
        raise MulticaCLIError(f"multica executable not found: {argv[0]!r}") from exc
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()
        raise MulticaCLIError(f"multica exited {proc.returncode}: {detail}")
    return proc.stdout


class MulticaCLI:
    """Thin, typed wrapper over the ``multica`` CLI used by the bridge."""

    def __init__(self, bin: str = "multica", *, runner: Runner | None = None) -> None:
        self._bin = bin
        self._runner: Runner = runner or default_runner

    @property
    def bin(self) -> str:
        return self._bin

    def is_available(self) -> bool:
        """Return True when the multica CLI is on PATH."""
        return shutil.which(self._bin) is not None

    def _run_json(self, argv: list[str]) -> Any:
        out = self._runner(argv)
        if not out.strip():
            return None
        try:
            return json.loads(out)
        except json.JSONDecodeError as exc:
            raise MulticaCLIError(f"multica returned non-JSON output: {out!r}") from exc

    def create_issue(
        self,
        *,
        assignee_id: str,
        title: str,
        description_file: str,
        status: str = "todo",
    ) -> dict[str, Any]:
        """Create a Multica issue assigned to ``assignee_id`` and return the raw JSON."""
        argv = [
            self._bin,
            "issue",
            "create",
            "--assignee-id",
            assignee_id,
            "--status",
            status,
            "--title",
            title,
            "--description-file",
            description_file,
            "--output",
            "json",
        ]
        data = self._run_json(argv)
        if not isinstance(data, dict):
            raise MulticaCLIError(f"multica issue create returned non-object: {data!r}")
        return data

    def list_comments(self, *, issue_id: str, since: str | None = None) -> list[Comment]:
        """List comments on ``issue_id`` created after ``since`` (RFC3339).

        ``--output json`` is forced because the list command defaults to table.
        ``--since`` reads are never folded, so the raw comment array is returned.
        """
        argv = [self._bin, "issue", "comment", "list", issue_id, "--output", "json"]
        if since:
            argv += ["--since", since]
        data = self._run_json(argv)
        if data is None:
            return []
        if not isinstance(data, list):
            raise MulticaCLIError(f"multica comment list returned non-array: {data!r}")
        return [_parse_comment(c) for c in data if isinstance(c, dict)]


def _parse_comment(raw: dict[str, Any]) -> Comment:
    return Comment(
        id=str(raw.get("id", "")),
        issue_id=str(raw.get("issue_id", "")),
        author_id=str(raw.get("author_id", "")),
        author_type=str(raw.get("author_type", "")),
        content=str(raw.get("content", "")),
        created_at=str(raw.get("created_at", "")),
        parent_id=raw.get("parent_id"),
    )


def extract_issue_id(data: dict[str, Any]) -> str:
    """Extract the issue id from a multica issue create/get response.

    Tolerates both the canonical flat shape (``{"id": ...}``) and wrapped shapes
    (``{"issue": {...}}`` / ``{"data": {...}}``).
    """
    for key in ("id", "issue_id"):
        val = data.get(key)
        if isinstance(val, str) and val:
            return val
    inner = data.get("issue") if isinstance(data.get("issue"), dict) else data.get("data")
    if isinstance(inner, dict):
        return extract_issue_id(inner)
    raise MulticaCLIError(f"could not find issue id in response: {data!r}")

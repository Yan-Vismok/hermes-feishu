"""Command-line interface.

Exposes the ``hermes-feishu`` console script (see pyproject.toml) and provides
:class:`MulticaCli`, a thin wrapper around the ``multica`` CLI that centralizes
subprocess invocation, JSON parsing, and error handling so backend code does
not scatter ``subprocess`` calls.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import __version__
from .__main__ import main as run_main

logger = logging.getLogger(__name__)


class MulticaCliError(RuntimeError):
    """Raised when a ``multica`` CLI invocation fails or returns bad output."""


@dataclass
class CreatedIssue:
    """A newly created Multica issue.

    Carries the issue id plus its **server-side** ``created_at`` (when the CLI
    returns it) so callers can seed timestamps from server time rather than the
    local clock.
    """

    id: str
    created_at: str | None = None


class MulticaCli:
    """Thin wrapper around the ``multica`` CLI (subprocess + JSON + errors).

    All commands run with ``--output json`` so results parse cleanly. Errors
    surface as :class:`MulticaCliError` with the captured stderr.
    """

    def __init__(self, bin: str = "multica", *, cwd: str | Path | None = None) -> None:
        self.bin = bin
        self.cwd = str(cwd) if cwd else None

    def _run(self, args: list[str]) -> Any:
        """Run ``multica <args...>`` and return parsed JSON output.

        stdout is decoded as UTF-8 explicitly (with ``errors="replace"``) rather
        than relying on the host locale. On a non-UTF-8 Windows codepage
        ``text=True`` alone would decode the Multica CLI's UTF-8 output (e.g. an
        agent reply containing Chinese) using the locale codepage and produce
        mojibake before it ever reaches ``json.loads``.
        """
        cmd = [self.bin, *args]
        logger.debug("MulticaCli run: %s", " ".join(cmd))
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                cwd=self.cwd,
                check=False,
            )
        except FileNotFoundError as exc:
            raise MulticaCliError(f"multica CLI not found: {self.bin}") from exc

        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout).strip()
            raise MulticaCliError(
                f"multica {' '.join(args[:2])} failed (rc={proc.returncode}): {detail}"
            )

        out = proc.stdout.strip()
        if not out:
            return None
        try:
            return json.loads(out)
        except json.JSONDecodeError as exc:
            raise MulticaCliError(f"multica returned non-JSON output: {out[:200]}") from exc

    def create_issue(
        self,
        *,
        assignee_id: str,
        title: str,
        description_file: str | Path,
        status: str = "todo",
    ) -> CreatedIssue:
        """Create an issue assigned to an agent; return the new issue id + created_at."""
        result = self._run(
            [
                "issue",
                "create",
                "--assignee-id",
                assignee_id,
                "--status",
                status,
                "--title",
                title,
                "--description-file",
                str(description_file),
                "--output",
                "json",
            ]
        )
        if not isinstance(result, dict) or not result.get("id"):
            raise MulticaCliError(f"multica issue create returned no id: {result!r}")
        return CreatedIssue(id=str(result["id"]), created_at=result.get("created_at"))

    def list_comments(self, issue_id: str, *, since: str | None = None) -> list[dict]:
        """List comments on an issue, optionally since an RFC3339 timestamp."""
        args = ["issue", "comment", "list", issue_id, "--output", "json"]
        if since:
            args += ["--since", since]
        result = self._run(args)
        if result is None:
            return []
        if isinstance(result, list):
            return result
        if isinstance(result, dict):
            # be defensive about wrapped shapes
            return result.get("comments") or result.get("data") or []
        return []

    def add_comment(self, issue_id: str, *, content_file: str) -> dict:
        """Append a comment using a UTF-8 file (required for Windows safety)."""
        result = self._run(
            [
                "issue",
                "comment",
                "add",
                issue_id,
                "--content-file",
                content_file,
                "--output",
                "json",
            ]
        )
        return result if isinstance(result, dict) else {}


def build_parser() -> argparse.ArgumentParser:
    """Build the top-level argument parser."""
    parser = argparse.ArgumentParser(
        prog="hermes-feishu",
        description="Hermes -> Feishu bridge for Multica agents.",
    )
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("run", help="Start the bridge (default).")
    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI entry point."""
    args = build_parser().parse_args(argv)
    if args.command in (None, "run"):
        asyncio.run(run_main())
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Persistent runtime state.

Stores bridge runtime state as JSON under the configured state directory:

* ``msg_to_issue`` - maps a Feishu message id to the Multica issue id created
  for it, so a duplicate inbound message does not create a second issue.
* ``cursors`` - maps an issue id to the RFC3339 timestamp of the last reply
  delivered for it, so polling does not re-deliver the same reply.

A non-persistent in-flight set (``_inflight``) backs the reserve/commit/release
reservation protocol used by the engine to close the trigger TOCTOU: a Feishu
WebSocket re-delivery of the same ``msg_id`` while the first trigger is still
running must not create a second issue.

The lower-level :func:`ensure_state_dir` / :func:`load_json` / :func:`save_json`
helpers are kept for other modules and tests.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any


def ensure_state_dir(path: str | Path) -> Path:
    """Create the state directory if missing and return it."""
    p = Path(path)
    p.mkdir(parents=True, exist_ok=True)
    return p


def load_json(path: str | Path, default: Any = None) -> Any:
    """Load a JSON state file, returning ``default`` when absent or invalid."""
    p = Path(path)
    if not p.exists():
        return default
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return default


def save_json(path: str | Path, data: Any) -> None:
    r"""Persist ``data`` as pretty JSON to ``path`` atomically.

    Writes to a sibling temp file then ``os.replace``\s it into place, so the
    state file is never observed half-written - crash-safe, and safe if two
    writers ever race (last write wins, no torn JSON). Within one asyncio loop
    state writes are synchronous (no ``await``), so they cannot interleave; the
    atomic replace is belt-and-suspenders for crash recovery and any future
    thread use.
    """
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(data, ensure_ascii=False, indent=2)
    tmp = p.parent / f".{p.name}.tmp"
    tmp.write_text(payload, encoding="utf-8")
    os.replace(tmp, p)


class BridgeState:
    """Persistent bridge state: message->issue dedup + per-issue poll cursor.

    Concurrency: one ``BridgeState`` per Feishu app (M2-A wires
    ``state/<app_id>/`` per channel), so apps never share state. All mutating
    methods (``reserve_msg``/``commit_msg``/``set_msg``/``set_cursor``) are
    **synchronous** - they mutate the in-memory ``_data`` and persist via
    :func:`save_json` with no ``await`` in between. Within one asyncio event
    loop that makes each read-modify-write atomic w.r.t. the loop, so the many
    poll tasks an engine spawns cannot interleave and corrupt state; persistence
    is additionally atomic (temp + ``os.replace``).
    """

    FILENAME = "bridge_state.json"

    def __init__(self, state_dir: str | Path) -> None:
        self.dir = ensure_state_dir(state_dir)
        self.path = self.dir / self.FILENAME
        data = load_json(self.path, default=None)
        if not isinstance(data, dict):
            data = {}
        self._data: dict[str, Any] = {
            "msg_to_issue": data.get("msg_to_issue") or {},
            "cursors": data.get("cursors") or {},
            "card_callbacks": data.get("card_callbacks") or {},
        }
        # In-flight trigger reservations (msg_id set). In-memory only: not
        # persisted, so a crash mid-trigger does not permanently block a
        # message. The committed msg_to_issue map is what survives restarts.
        self._inflight: set[str] = set()
        self._callback_inflight: set[str] = set()

    # -- message -> issue dedup -------------------------------------------

    def has_msg(self, msg_id: str) -> bool:
        """True if an issue is committed OR a trigger is in flight for ``msg_id``.

        Covering the in-flight case is what closes the trigger TOCTOU: a
        re-delivery that arrives while the first trigger is still running sees
        this and skips instead of creating a second issue.
        """
        return msg_id in self._data["msg_to_issue"] or msg_id in self._inflight

    def get_issue_id(self, msg_id: str) -> str | None:
        """Return the committed issue id for ``msg_id``, or None."""
        return self._data["msg_to_issue"].get(msg_id)

    def reserve_msg(self, msg_id: str) -> bool:
        """Reserve ``msg_id`` for an in-flight trigger.

        Returns True if the id was free (neither committed nor reserved) and is
        now reserved; False if it is already taken. Must be paired with either
        :meth:`commit_msg` (trigger succeeded) or :meth:`release_msg` (trigger
        failed) so the reservation does not leak.
        """
        if self.has_msg(msg_id):
            return False
        self._inflight.add(msg_id)
        return True

    def commit_msg(self, msg_id: str, issue_id: str) -> None:
        """Commit the issue id for a previously-reserved ``msg_id`` (persisted)."""
        self._inflight.discard(msg_id)
        self._data["msg_to_issue"][msg_id] = issue_id
        self._save()

    def release_msg(self, msg_id: str) -> None:
        """Release an in-flight reservation so a retry can re-trigger.

        No-op if ``msg_id`` was already committed (trigger succeeded) - a
        successful trigger must remain deduped.
        """
        if msg_id in self._data["msg_to_issue"]:
            return
        self._inflight.discard(msg_id)

    def set_msg(self, msg_id: str, issue_id: str) -> None:
        """Record the issue id created for ``msg_id`` (commit directly).

        Kept for direct callers/tests; clears any in-flight reservation first.
        """
        self._inflight.discard(msg_id)
        self._data["msg_to_issue"][msg_id] = issue_id
        self._save()

    # -- poll cursor ------------------------------------------------------

    def get_cursor(self, issue_id: str) -> str | None:
        """Return the last-delivered reply timestamp for ``issue_id``."""
        return self._data["cursors"].get(issue_id)

    def set_cursor(self, issue_id: str, cursor: str) -> None:
        """Record the cursor (last reply timestamp) for ``issue_id``."""
        self._data["cursors"][issue_id] = cursor
        self._save()

    # -- card callback dedup ---------------------------------------------

    def reserve_callback(self, event_id: str) -> bool:
        """Reserve a callback key, rejecting persisted or concurrent duplicates."""
        if not event_id or event_id in self._data["card_callbacks"]:
            return False
        if event_id in self._callback_inflight:
            return False
        self._callback_inflight.add(event_id)
        return True

    def commit_callback(self, event_id: str, issue_id: str) -> None:
        self._callback_inflight.discard(event_id)
        self._data["card_callbacks"][event_id] = issue_id
        self._save()

    def release_callback(self, event_id: str) -> None:
        self._callback_inflight.discard(event_id)

    def _save(self) -> None:
        save_json(self.path, self._data)

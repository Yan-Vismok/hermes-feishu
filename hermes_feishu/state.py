"""Persistent runtime state.

Stores:
* ``feishu_msg_id -> issue_id`` so a repeated inbound message never creates a
  second issue (dedup).
* per-message ``replied`` flag so a duplicate inbound message does not re-send
  the agent's reply.
* per-issue poll cursor (RFC3339 timestamp) for durability across restarts.

Persisted as a single JSON file under the configured state directory. The module
also keeps the small generic JSON helpers used elsewhere (and covered by the
M1-A scaffold tests).
"""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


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
    """Persist ``data`` as pretty JSON to ``path``."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


class StateStore:
    """Async-safe, JSON-backed bridge state.

    The on-disk schema is::

        {
          "messages": {"<feishu_msg_id>": {"issue_id": "...", "replied": false}},
          "cursors":  {"<issue_id>": "<RFC3339 ts>"}
        }

    File I/O is brief and synchronous, guarded by an asyncio lock - adequate for
    the M1 single-user volume.
    """

    def __init__(self, state_dir: str | Path, *, filename: str = "bridge.json") -> None:
        self._path = Path(state_dir) / filename
        self._lock = asyncio.Lock()
        self._data: dict[str, Any] = {"messages": {}, "cursors": {}}
        self._loaded = False

    def _load(self) -> None:
        if self._loaded:
            return
        loaded = load_json(self._path, default=None)
        if isinstance(loaded, dict):
            messages = loaded.get("messages") or {}
            cursors = loaded.get("cursors") or {}
            self._data = {
                "messages": messages if isinstance(messages, dict) else {},
                "cursors": cursors if isinstance(cursors, dict) else {},
            }
        self._loaded = True

    async def _save(self) -> None:
        ensure_state_dir(self._path.parent)
        save_json(self._path, self._data)

    async def get_issue_id(self, msg_id: str) -> str | None:
        """Return the issue id already created for ``msg_id``, or None."""
        async with self._lock:
            self._load()
            rec = self._data["messages"].get(msg_id)
            return rec.get("issue_id") if isinstance(rec, dict) else None

    async def remember_issue(self, msg_id: str, issue_id: str) -> None:
        """Record that ``msg_id`` produced ``issue_id`` (not yet replied)."""
        async with self._lock:
            self._load()
            self._data["messages"][msg_id] = {"issue_id": issue_id, "replied": False}
            await self._save()

    async def is_replied(self, msg_id: str) -> bool:
        """Return True if a reply has already been delivered for ``msg_id``."""
        async with self._lock:
            self._load()
            rec = self._data["messages"].get(msg_id)
            return bool(isinstance(rec, dict) and rec.get("replied"))

    async def mark_replied(self, msg_id: str) -> None:
        """Mark that the reply for ``msg_id`` has been delivered to Feishu."""
        async with self._lock:
            self._load()
            rec = self._data["messages"].get(msg_id)
            if isinstance(rec, dict):
                rec["replied"] = True
            else:
                self._data["messages"][msg_id] = {"issue_id": "", "replied": True}
            await self._save()

    async def get_cursor(self, issue_id: str) -> str | None:
        """Return the persisted poll cursor for ``issue_id``, or None."""
        async with self._lock:
            self._load()
            return self._data["cursors"].get(issue_id)

    async def set_cursor(self, issue_id: str, ts: str) -> None:
        """Persist the poll cursor for ``issue_id``."""
        async with self._lock:
            self._load()
            self._data["cursors"][issue_id] = ts
            await self._save()

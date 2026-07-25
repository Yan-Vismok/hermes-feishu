"""Persistent runtime state.

Stores bridge runtime state as JSON under the configured state directory:

* ``msg_to_issue`` - maps a Feishu message id to the Multica issue id created
  for it, so a duplicate inbound message does not create a second issue.
* ``delivered`` - maps an issue id to the id of the last agent comment that
  was delivered back to the user, so polling does not re-deliver the same
  reply. Dedup is by **comment id**, not timestamp: a timestamp cursor is
  skew/precision fragile (same-second replies, local-vs-server clock drift),
  whereas a comment id is an exact, server-authored handle.

The lower-level :func:`ensure_state_dir` / :func:`load_json` / :func:`save_json`
helpers are kept for other modules and tests.
"""

from __future__ import annotations

import json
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
    """Persist ``data`` as pretty JSON to ``path``."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


class BridgeState:
    """Persistent bridge state: message->issue dedup + per-issue delivered id."""

    FILENAME = "bridge_state.json"

    def __init__(self, state_dir: str | Path) -> None:
        self.dir = ensure_state_dir(state_dir)
        self.path = self.dir / self.FILENAME
        data = load_json(self.path, default=None)
        if not isinstance(data, dict):
            data = {}
        self._data: dict[str, Any] = {
            "msg_to_issue": data.get("msg_to_issue") or {},
            "delivered": data.get("delivered") or {},
        }

    # -- message -> issue dedup -------------------------------------------

    def has_msg(self, msg_id: str) -> bool:
        """True if an issue was already created for this Feishu message id."""
        return msg_id in self._data["msg_to_issue"]

    def get_issue_id(self, msg_id: str) -> str | None:
        """Return the issue id for ``msg_id``, or None."""
        return self._data["msg_to_issue"].get(msg_id)

    def set_msg(self, msg_id: str, issue_id: str) -> None:
        """Record the issue id created for ``msg_id``."""
        self._data["msg_to_issue"][msg_id] = issue_id
        self._save()

    # -- delivered-comment dedup ------------------------------------------

    def get_delivered(self, issue_id: str) -> str | None:
        """Return the id of the last agent comment delivered for ``issue_id``."""
        return self._data["delivered"].get(issue_id)

    def set_delivered(self, issue_id: str, comment_id: str) -> None:
        """Record the last delivered agent comment id for ``issue_id``.

        Only called after the reply is confirmed sent to the user, so a send
        failure never marks a reply as delivered (it stays re-fetchable).
        """
        self._data["delivered"][issue_id] = comment_id
        self._save()

    def _save(self) -> None:
        save_json(self.path, self._data)

"""Persistent runtime state.

Stores per-chat / per-agent runtime state (conversation cursors, last seen
messages, etc.) as JSON files under the configured state directory. The schema
is finalized alongside the engine in M1-C; this module exposes load/save
helpers over the state directory.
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
"""Smoke tests for the M1-A scaffold."""

from __future__ import annotations

from hermes_feishu import __version__
from hermes_feishu.config import Settings, load_agent_routes
from hermes_feishu.state import ensure_state_dir, load_json, save_json


def test_version_string():
    assert isinstance(__version__, str) and __version__


def test_settings_defaults():
    s = Settings()
    assert s.multica_bin == "multica"
    assert s.log_level == "INFO"


def test_agent_routes_load_or_empty():
    routes = load_agent_routes()
    assert isinstance(routes, list)


def test_state_json_roundtrip(tmp_path):
    d = ensure_state_dir(tmp_path / "state")
    f = d / "x.json"
    save_json(f, {"a": 1})
    assert load_json(f) == {"a": 1}

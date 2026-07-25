"""Tests for per-app config + credential resolution (M2-A).

Covers the move from M1's single global ``FEISHU_APP_ID``/``FEISHU_APP_SECRET``
to M2's per-app secrets read from ``FEISHU_APP_SECRET__<APP_ID>`` env vars, plus
routing-table validation (non-empty fields, duplicate app-id detection).
"""

from __future__ import annotations

import pytest
import yaml
from pydantic import ValidationError

from hermes_feishu.config import (
    AgentRoute,
    ResolvedRoute,
    app_secret_env_var,
    load_agent_routes,
    resolve_app_secret,
    resolve_routes,
)

# --- per-app secret env convention ----------------------------------------


def test_app_secret_env_var_convention():
    assert app_secret_env_var("cli_a1b2") == "FEISHU_APP_SECRET__cli_a1b2"


def test_resolve_app_secret_reads_env_mapping():
    env = {"FEISHU_APP_SECRET__cli_a": "secret-a"}
    assert resolve_app_secret("cli_a", env) == "secret-a"


def test_resolve_app_secret_empty_when_missing():
    assert resolve_app_secret("cli_x", {}) == ""


def test_resolve_app_secret_blank_treated_as_missing():
    # an explicitly-blank secret is not a usable credential
    assert resolve_app_secret("cli_x", {"FEISHU_APP_SECRET__cli_x": ""}) == ""


# --- resolve_routes -------------------------------------------------------


def test_resolve_routes_pairs_secret_and_marks_has_secret():
    routes = [
        AgentRoute(feishu_app_id="cli_a", multica_agent_id="agent-a"),
        AgentRoute(feishu_app_id="cli_b", multica_agent_id="agent-b"),
    ]
    resolved = resolve_routes(routes, {"FEISHU_APP_SECRET__cli_a": "sa"})

    assert len(resolved) == 2
    assert isinstance(resolved[0], ResolvedRoute)
    assert resolved[0].app_secret == "sa"
    assert resolved[0].has_secret
    assert resolved[1].app_secret == ""
    assert not resolved[1].has_secret
    # convenience accessors delegate to the underlying route
    assert resolved[0].feishu_app_id == "cli_a"
    assert resolved[0].multica_agent_id == "agent-a"
    assert resolved[0].name is None


def test_resolve_routes_preserves_order():
    routes = [
        AgentRoute(feishu_app_id="cli_b", multica_agent_id="agent-b"),
        AgentRoute(feishu_app_id="cli_a", multica_agent_id="agent-a"),
    ]
    resolved = resolve_routes(routes, {})
    assert [r.feishu_app_id for r in resolved] == ["cli_b", "cli_a"]


# --- routing-table validation --------------------------------------------


def _write_routes(tmp_path, agents):
    f = tmp_path / "agents.yaml"
    f.write_text(yaml.safe_dump({"agents": agents}), encoding="utf-8")
    return f


def test_load_agent_routes_loads_multiple_unique_routes(tmp_path):
    f = _write_routes(
        tmp_path,
        [
            {"feishu_app_id": "cli_a", "multica_agent_id": "agent-a", "name": "a"},
            {"feishu_app_id": "cli_b", "multica_agent_id": "agent-b"},
        ],
    )
    routes = load_agent_routes(f)
    assert [r.feishu_app_id for r in routes] == ["cli_a", "cli_b"]
    assert routes[0].name == "a"
    assert routes[1].name is None


def test_load_agent_routes_rejects_duplicate_app_id(tmp_path):
    f = _write_routes(
        tmp_path,
        [
            {"feishu_app_id": "cli_a", "multica_agent_id": "agent-a"},
            {"feishu_app_id": "cli_a", "multica_agent_id": "agent-a2"},
        ],
    )
    with pytest.raises(ValueError, match="Duplicate"):
        load_agent_routes(f)


def test_load_agent_routes_rejects_empty_app_id(tmp_path):
    f = _write_routes(tmp_path, [{"feishu_app_id": "", "multica_agent_id": "agent-a"}])
    with pytest.raises(ValidationError):
        load_agent_routes(f)


def test_load_agent_routes_rejects_empty_agent_id(tmp_path):
    f = _write_routes(tmp_path, [{"feishu_app_id": "cli_a", "multica_agent_id": ""}])
    with pytest.raises(ValidationError):
        load_agent_routes(f)


def test_load_agent_routes_returns_empty_when_file_absent(tmp_path):
    assert load_agent_routes(tmp_path / "missing.yaml") == []

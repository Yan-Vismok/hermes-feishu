"""Tests for the agent router (M1-C)."""

from __future__ import annotations

from hermes_feishu.config import AgentRoute
from hermes_feishu.router import Router


def test_router_resolve_by_app_id():
    router = Router([AgentRoute(feishu_app_id="cli_a", multica_agent_id="agent-a", name="a")])
    assert router.resolve("cli_a").multica_agent_id == "agent-a"
    assert router.resolve("cli_unknown") is None


def test_router_routes_returns_all():
    routes = [
        AgentRoute(feishu_app_id="cli_a", multica_agent_id="agent-a"),
        AgentRoute(feishu_app_id="cli_b", multica_agent_id="agent-b"),
    ]
    router = Router(routes)
    assert len(router.routes()) == 2
    app_ids = {r.feishu_app_id for r in router.routes()}
    assert app_ids == {"cli_a", "cli_b"}


def test_router_empty_when_no_routes():
    router = Router([])
    assert router.routes() == []
    assert router.resolve("anything") is None

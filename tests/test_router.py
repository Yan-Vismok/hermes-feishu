"""Tests for the router (M1-C).

Covers Feishu-app -> agent resolution and the optional sender whitelist. The
router is config-driven; these tests construct routes directly so they do not
depend on ``config/agents.yaml``.
"""

from __future__ import annotations

from hermes_feishu.config import AgentRoute
from hermes_feishu.router import InboundMessage, Router


def test_router_resolves_known_app():
    route = AgentRoute(feishu_app_id="app1", multica_agent_id="agent-1")
    router = Router([route])
    assert router.resolve("app1") is route
    assert router.resolve("unknown") is None


def test_router_routes_listed():
    router = Router(
        [
            AgentRoute(feishu_app_id="app1", multica_agent_id="a1"),
            AgentRoute(feishu_app_id="app2", multica_agent_id="a2"),
        ]
    )
    assert {r.feishu_app_id for r in router.routes()} == {"app1", "app2"}


def test_resolve_agent_allows_anyone_when_no_whitelist():
    route = AgentRoute(feishu_app_id="app1", multica_agent_id="agent-1")
    router = Router([route])
    assert router.resolve_agent("app1", "anyone") is route
    assert router.resolve_agent("app1", None) is route


def test_resolve_agent_whitelist_admits_listed_sender():
    route = AgentRoute(
        feishu_app_id="app1",
        multica_agent_id="agent-1",
        allowed_users=["ou_alice", "ou_bob"],
    )
    router = Router([route])
    assert router.resolve_agent("app1", "ou_alice") is route
    assert router.resolve_agent("app1", "ou_bob") is route


def test_resolve_agent_whitelist_rejects_unlisted_sender():
    route = AgentRoute(
        feishu_app_id="app1",
        multica_agent_id="agent-1",
        allowed_users=["ou_alice"],
    )
    router = Router([route])
    assert router.resolve_agent("app1", "ou_eve") is None


def test_resolve_agent_whitelist_ignored_for_unknown_app():
    route = AgentRoute(feishu_app_id="app1", multica_agent_id="agent-1", allowed_users=[])
    router = Router([route])
    assert router.resolve_agent("other-app", "ou_alice") is None


def test_inbound_message_dataclass():
    msg = InboundMessage(
        feishu_app_id="app1", chat_id="oc_c", user_id="ou_u", text="hello"
    )
    assert msg.text == "hello"
    assert msg.feishu_app_id == "app1"

"""Message routing.

Resolves which Multica agent should handle an inbound message based on the
Feishu app it arrived through, and applies an optional per-route sender
whitelist. The mapping is config-driven (``config/agents.yaml``) so M1's single
link extends to several app/agent pairs in M2 without code changes.
"""

from __future__ import annotations

from dataclasses import dataclass

from .config import AgentRoute, load_agent_routes


@dataclass
class InboundMessage:
    """Normalized inbound message coming from a channel."""

    feishu_app_id: str
    chat_id: str
    user_id: str
    text: str


class Router:
    """Maps Feishu apps to Multica agents and back."""

    def __init__(self, routes: list[AgentRoute] | None = None) -> None:
        self._by_app: dict[str, AgentRoute] = {}
        for r in routes or load_agent_routes():
            self._by_app[r.feishu_app_id] = r

    def resolve(self, feishu_app_id: str) -> AgentRoute | None:
        """Return the agent route for a Feishu app id, or None if unknown."""
        return self._by_app.get(feishu_app_id)

    def resolve_agent(
        self, feishu_app_id: str, user_id: str | None = None
    ) -> AgentRoute | None:
        """Resolve a route, applying the optional sender whitelist.

        Returns None when the app is unknown or ``user_id`` is not on the
        route's ``allowed_users`` list (an empty list allows everyone).
        """
        route = self._by_app.get(feishu_app_id)
        if route is None:
            return None
        allowed = route.allowed_users or []
        if allowed and user_id is not None and user_id not in allowed:
            return None
        return route

    def routes(self) -> list[AgentRoute]:
        """Return all known routes."""
        return list(self._by_app.values())

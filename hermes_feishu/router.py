"""Message routing.

Resolves which Multica agent should handle an inbound message based on the
Feishu app it arrived through, and routes outbound messages back to the right
channel. The routing table is loaded from ``config/agents.yaml``.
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
    """Maps Feishu apps to Multica agents and back.

    Pass an explicit route list (possibly empty) to override the config file;
    pass ``None`` (the default) to load from ``agents.yaml``.
    """

    def __init__(self, routes: list[AgentRoute] | None = None) -> None:
        self._by_app: dict[str, AgentRoute] = {}
        for r in routes if routes is not None else load_agent_routes():
            self._by_app[r.feishu_app_id] = r

    def resolve(self, feishu_app_id: str) -> AgentRoute | None:
        """Return the agent route for a Feishu app id, or None if unknown."""
        return self._by_app.get(feishu_app_id)

    def routes(self) -> list[AgentRoute]:
        """Return all known routes."""
        return list(self._by_app.values())

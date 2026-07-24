"""Tests for the bridge engine (M1-C).

Uses a fake Channel and a fake Backend - no real Feishu or Multica. Verifies
routing, message->issue dedup, trigger, poll, and reply delivery.
"""

from __future__ import annotations

import asyncio

from hermes_feishu.backend.base import Backend
from hermes_feishu.channel.base import Channel
from hermes_feishu.config import AgentRoute, Settings
from hermes_feishu.engine import Engine
from hermes_feishu.router import Router
from hermes_feishu.state import BridgeState


class FakeChannel(Channel):
    """In-memory channel that records send_reply calls and exposes app_id."""

    name = "fake"

    def __init__(self, app_id: str = "cli_a") -> None:
        self.app_id = app_id
        self._handler = None
        self.sent: list[tuple] = []

    async def start(self) -> None:
        return None

    async def stop(self) -> None:
        return None

    async def on_message(self, handler) -> None:
        self._handler = handler

    async def send_reply(self, chat_id, text, card=None) -> None:
        self.sent.append((chat_id, text, card))


class FakeBackend(Backend):
    """In-memory backend; ``reply`` controls what await_reply returns."""

    name = "fake"

    def __init__(self, issue_id: str = "issue-1", reply: str | None = None) -> None:
        self.issue_id = issue_id
        self.reply = reply
        self.triggered: list[tuple] = []

    async def trigger_agent(self, agent_id, text) -> str:
        self.triggered.append((agent_id, text))
        return self.issue_id

    async def await_reply(self, issue_id, since=None) -> str | None:
        return self.reply


def _engine(
    tmp_path,
    channel=None,
    backend=None,
    routes=None,
    *,
    poll_interval=0.01,
    poll_timeout=0.05,
):
    channel = channel or FakeChannel()
    backend = backend or FakeBackend()
    routes = (
        routes
        if routes is not None
        else [AgentRoute(feishu_app_id="cli_a", multica_agent_id="agent-a")]
    )
    return Engine(
        Settings(),
        channel,
        backend,
        Router(routes),
        BridgeState(tmp_path),
        poll_interval=poll_interval,
        poll_timeout=poll_timeout,
    )


async def _drain(engine: Engine) -> None:
    """Let any background poll tasks finish."""
    tasks = list(engine._tasks)
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)
    await asyncio.sleep(0)


async def test_engine_triggers_and_delivers_reply(tmp_path):
    channel = FakeChannel()
    backend = FakeBackend(reply="agent answer")
    engine = _engine(tmp_path, channel=channel, backend=backend, poll_timeout=2.0)

    await engine._on_message("chat1", "msg1", "hi", "sender1")
    await _drain(engine)

    assert backend.triggered == [("agent-a", "hi")]
    assert ("chat1", "agent answer", None) in channel.sent


async def test_engine_dedups_duplicate_message(tmp_path):
    backend = FakeBackend(reply=None)
    engine = _engine(tmp_path, backend=backend, poll_timeout=0.05)

    await engine._on_message("chat1", "msg1", "hi", "sender1")
    await _drain(engine)
    # same message id again -> must not trigger a second issue
    await engine._on_message("chat1", "msg1", "hi again", "sender1")
    await _drain(engine)

    assert len(backend.triggered) == 1
    assert engine.state.get_issue_id("msg1") == "issue-1"


async def test_engine_no_route_sends_notice_and_does_not_trigger(tmp_path):
    channel = FakeChannel(app_id="cli_unknown")
    backend = FakeBackend()
    engine = _engine(tmp_path, channel=channel, backend=backend, routes=[])

    await engine._on_message("chat1", "msg1", "hi", "sender1")
    await _drain(engine)

    assert backend.triggered == []
    assert any("未配置" in text for _, text, _ in channel.sent)


async def test_engine_trigger_failure_sends_error_notice(tmp_path):
    class FailBackend(FakeBackend):
        async def trigger_agent(self, agent_id, text) -> str:
            raise RuntimeError("boom")

    channel = FakeChannel()
    backend = FailBackend(reply=None)
    engine = _engine(tmp_path, channel=channel, backend=backend, poll_timeout=0.05)

    await engine._on_message("chat1", "msg1", "hi", "sender1")
    await _drain(engine)

    assert any("触发 agent 失败" in text for _, text, _ in channel.sent)


async def test_engine_poll_timeout_sends_nothing(tmp_path):
    backend = FakeBackend(reply=None)  # never replies
    engine = _engine(tmp_path, backend=backend, poll_interval=0.01, poll_timeout=0.05)

    await engine._on_message("chat1", "msg1", "hi", "sender1")
    await _drain(engine)
    # give the timeout a moment to elapse and the task to finish
    await asyncio.sleep(0.08)

    assert engine.channel.sent == []


async def test_engine_routes_via_channel_app_id(tmp_path):
    channel = FakeChannel(app_id="cli_b")
    backend = FakeBackend(reply="ok")
    routes = [
        AgentRoute(feishu_app_id="cli_a", multica_agent_id="agent-a"),
        AgentRoute(feishu_app_id="cli_b", multica_agent_id="agent-b"),
    ]
    engine = _engine(tmp_path, channel=channel, backend=backend, routes=routes, poll_timeout=2.0)

    await engine._on_message("chat1", "msg1", "hi", "sender1")
    await _drain(engine)

    assert backend.triggered == [("agent-b", "hi")]

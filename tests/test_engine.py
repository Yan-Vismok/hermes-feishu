"""Tests for the bridge engine (M1-C).

Uses a fake Channel and a fake Backend - no real Feishu or Multica. Verifies
routing, message->issue dedup, trigger, poll, and reply delivery.
"""

from __future__ import annotations

import asyncio

from hermes_feishu.backend.base import Backend, Reply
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

    async def await_reply(self, issue_id, *, since=None, skip_comment_id=None) -> Reply | None:
        if self.reply is None:
            return None
        return Reply(content=self.reply, comment_id="fake-cmt-1")


def _engine(
    tmp_path,
    channel=None,
    backend=None,
    routes=None,
    *,
    poll_interval=0.01,
    poll_timeout=0.05,
    send_attempts=2,
    send_retry_backoff=0.0,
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
        send_attempts=send_attempts,
        send_retry_backoff=send_retry_backoff,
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


# --- defect regression (KAP-19 hardening) -----------------------------------


async def test_engine_send_failure_leaves_reply_undelivered(tmp_path):
    """Defect 2: when send_reply keeps failing the reply is not marked delivered,
    so it stays re-fetchable. The reply is attempted (retried) but the dedup id
    is only recorded on a confirmed successful send."""

    class FailSendChannel(FakeChannel):
        async def send_reply(self, chat_id, text, card=None) -> None:
            raise RuntimeError("feishu down")

    channel = FailSendChannel()
    backend = FakeBackend(reply="agent answer")
    engine = _engine(
        tmp_path,
        channel=channel,
        backend=backend,
        poll_timeout=0.05,
        send_attempts=2,
        send_retry_backoff=0.0,
    )

    await engine._on_message("chat1", "msg1", "hi", "sender1")
    await _drain(engine)
    # give the timeout a moment to elapse
    await asyncio.sleep(0.08)

    # nothing was delivered, and the reply is not marked delivered
    assert channel.sent == []
    assert engine.state.get_delivered("issue-1") is None
    # but the issue was still created (only the send failed)
    assert engine.state.get_issue_id("msg1") == "issue-1"


async def test_engine_reserves_msg_id_during_slow_trigger(tmp_path):
    """Defect 3: a second inbound event with the same msg_id arriving while the
    first is still mid-trigger must not create a second issue. The in-memory
    in-flight reservation closes the check-then-set TOCTOU window."""

    class SlowBackend(FakeBackend):
        def __init__(self):
            super().__init__(issue_id="issue-1", reply=None)
            self.trigger_started = asyncio.Event()
            self.trigger_can_finish = asyncio.Event()

        async def trigger_agent(self, agent_id, text) -> str:
            self.trigger_started.set()
            # hold the trigger open so a concurrent same-msg_id event can arrive
            await asyncio.wait_for(self.trigger_can_finish.wait(), timeout=1.0)
            self.triggered.append((agent_id, text))
            return self.issue_id

    backend = SlowBackend()
    engine = _engine(tmp_path, backend=backend, poll_timeout=0.05)

    # start the first message (blocks inside trigger_agent)
    task1 = asyncio.create_task(engine._on_message("chat1", "msg_race", "first", "s1"))
    await backend.trigger_started.wait()
    # while the first is mid-trigger, deliver a duplicate msg_id
    await engine._on_message("chat1", "msg_race", "second", "s1")
    # release the first trigger and let everything settle
    backend.trigger_can_finish.set()
    await _drain(engine)
    await task1

    assert len(backend.triggered) == 1  # only the first created an issue
    assert engine.state.get_issue_id("msg_race") == "issue-1"

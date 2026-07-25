"""Tests for the bridge engine (M1-C + M1-E reliability fixes).

Uses a fake Channel and a fake Backend - no real Feishu or Multica. Verifies
routing, message->issue dedup, trigger, poll, reply delivery, and the M1-E
reliability regressions (defects 1/2/3).
"""

from __future__ import annotations

import asyncio
from unittest import mock

from hermes_feishu.backend.base import Backend, Reply, TriggerResult
from hermes_feishu.backend.multica import _parse_ts
from hermes_feishu.channel.base import Channel
from hermes_feishu.config import AgentRoute, Settings
from hermes_feishu.engine import Engine
from hermes_feishu.router import Router
from hermes_feishu.state import BridgeState

# Distinct, fixed timestamps used to assert cursor seeding/advancement without
# depending on the real wall clock.
ISSUE_TS = "2026-01-01T00:00:00Z"
REPLY_TS = "2030-01-01T00:00:00Z"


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

    def __init__(
        self,
        issue_id: str = "issue-1",
        reply: str | None = None,
        *,
        created_at: str | None = None,
        reply_created_at: str | None = None,
    ) -> None:
        self.issue_id = issue_id
        self.reply = reply
        self.created_at = created_at
        self.reply_created_at = reply_created_at
        self.triggered: list[tuple] = []

    async def trigger_agent(self, agent_id, text) -> TriggerResult:
        self.triggered.append((agent_id, text))
        return TriggerResult(issue_id=self.issue_id, created_at=self.created_at)

    async def await_reply(self, issue_id, since=None) -> Reply | None:
        if self.reply is None:
            return None
        return Reply(content=self.reply, created_at=self.reply_created_at)


def _engine(
    tmp_path,
    channel=None,
    backend=None,
    routes=None,
    *,
    poll_interval=0.01,
    poll_timeout=0.05,
    send_retries=3,
    send_backoff=0.0,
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
        send_retries=send_retries,
        send_backoff=send_backoff,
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
        async def trigger_agent(self, agent_id, text) -> TriggerResult:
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


# --- M1-E reliability regressions ------------------------------------------


class _FilteringBackend(Backend):
    """Mimics ``MulticaBackend.await_reply``'s strict ``cts <= since`` filter.

    Used so the engine-level defect-1 test does not need the real Multica CLI:
    a reply at ``reply_ts`` is returned only when the cursor ``since`` is
    strictly earlier, exactly like the production filter.
    """

    name = "filtering"

    def __init__(self, issue_ts: str, reply_ts: str, content: str) -> None:
        self.issue_ts = issue_ts
        self.reply_ts = reply_ts
        self.content = content
        self.triggered: list[tuple] = []

    async def trigger_agent(self, agent_id, text) -> TriggerResult:
        self.triggered.append((agent_id, text))
        return TriggerResult(issue_id="issue-1", created_at=self.issue_ts)

    async def await_reply(self, issue_id, since=None) -> Reply | None:
        since_ts = _parse_ts(since)
        rts = _parse_ts(self.reply_ts)
        if since_ts is not None and rts <= since_ts:
            return None  # filtered out -> reply "skipped"
        return Reply(content=self.content, created_at=self.reply_ts)


async def test_engine_seeds_cursor_from_server_issue_time_not_local_now(tmp_path):
    """Defect 1: the poll cursor is seeded from the issue's server-side
    ``created_at``, not local now.

    With the local clock 10s ahead of the Multica server, the old code seeded
    the cursor with local now; the strict ``<=`` reply filter then skipped the
    agent's (server-timestamped) reply forever and the 600s timeout dropped it.
    Seeding from the issue's server created_at keeps the cursor behind the
    reply so it is delivered.
    """
    issue_ts = "2026-07-25T10:00:00Z"  # server: issue created
    reply_ts = "2026-07-25T10:00:02Z"  # server: agent replied 2s later
    local_now = "2026-07-25T10:00:10Z"  # local clock 10s ahead of server

    backend = _FilteringBackend(issue_ts, reply_ts, "agent answer")
    channel = FakeChannel()
    engine = _engine(tmp_path, channel=channel, backend=backend, poll_timeout=2.0)

    with mock.patch("hermes_feishu.engine._utcnow_iso", return_value=local_now):
        await engine._on_message("chat1", "msg1", "hi", "sender1")
        await _drain(engine)

    # Cursor was seeded from the issue's server created_at (10:00:00), behind
    # the reply (10:00:02), so the reply was NOT filtered out and was delivered.
    assert ("chat1", "agent answer", None) in channel.sent
    # And after delivery the cursor advanced to the reply's server created_at.
    assert engine.state.get_cursor("issue-1") == reply_ts


class _FailingSendChannel(FakeChannel):
    """Channel whose send_reply raises until it has failed ``fail_times`` times."""

    def __init__(self, *, fail_times: int = 0) -> None:
        super().__init__()
        self.fail_times = fail_times
        self.attempts = 0

    async def send_reply(self, chat_id, text, card=None) -> None:
        self.attempts += 1
        if self.attempts <= self.fail_times:
            raise RuntimeError("feishu down")
        self.sent.append((chat_id, text, card))


async def test_engine_retries_send_then_delivers_and_advances_cursor(tmp_path):
    """Defect 2: a transient send failure is retried; once delivery succeeds
    the cursor advances to the reply's server created_at.

    Old code swallowed the send exception in ``_safe_send`` and advanced the
    cursor unconditionally, so a transient failure lost the reply.
    """
    channel = _FailingSendChannel(fail_times=2)  # 3rd attempt succeeds
    backend = FakeBackend(reply="agent answer", created_at=ISSUE_TS, reply_created_at=REPLY_TS)
    engine = _engine(tmp_path, channel=channel, backend=backend, poll_timeout=2.0)

    await engine._on_message("chat1", "msg1", "hi", "sender1")
    await _drain(engine)

    assert channel.attempts == 3  # 2 failed + 1 succeeded
    assert ("chat1", "agent answer", None) in channel.sent
    assert engine.state.get_cursor("issue-1") == REPLY_TS  # advanced to reply created_at


async def test_engine_keeps_cursor_when_send_always_fails(tmp_path):
    """Defect 2: if delivery keeps failing, the cursor must NOT advance (the
    reply is not consumed) so it can be retried; old code advanced the cursor
    and silently dropped the reply."""
    channel = _FailingSendChannel(fail_times=10**9)  # always fails
    backend = FakeBackend(reply="agent answer", created_at=ISSUE_TS, reply_created_at=REPLY_TS)
    engine = _engine(
        tmp_path,
        channel=channel,
        backend=backend,
        poll_interval=0.01,
        poll_timeout=0.05,
        send_retries=2,
        send_backoff=0.0,
    )

    await engine._on_message("chat1", "msg1", "hi", "sender1")
    await _drain(engine)
    await asyncio.sleep(0.1)  # let the poll timeout elapse

    assert channel.sent == []  # never delivered
    assert channel.attempts >= 2  # retries happened
    # Cursor stays at the issue's server created_at; it did NOT advance to the
    # reply's created_at (reply not consumed).
    assert engine.state.get_cursor("issue-1") == ISSUE_TS


async def test_engine_no_duplicate_issue_on_redelivery_while_trigger_in_flight(tmp_path):
    """Defect 3: a Feishu WS re-delivery of the same msg_id while the first
    trigger is still in flight must not create a second issue.

    Old code checked ``has_msg`` then yielded to the trigger subprocess then
    set the mapping (TOCTOU); a re-delivery in the gap created a duplicate.
    The engine now reserves the msg_id before yielding.
    """
    triggered = asyncio.Event()
    release = asyncio.Event()

    class SlowBackend(Backend):
        name = "slow"

        def __init__(self) -> None:
            self.triggered: list[tuple] = []

        async def trigger_agent(self, agent_id, text) -> TriggerResult:
            self.triggered.append((agent_id, text))
            triggered.set()
            await release.wait()  # simulate a slow trigger subprocess
            return TriggerResult(issue_id="iss-1", created_at=None)

        async def await_reply(self, issue_id, since=None) -> Reply | None:
            return None

    backend = SlowBackend()
    channel = FakeChannel()
    engine = _engine(tmp_path, channel=channel, backend=backend, poll_timeout=0.05)

    # First delivery: runs until trigger_agent blocks on `release`.
    task1 = asyncio.create_task(engine._on_message("chat1", "msg1", "hi", "sender1"))
    await triggered.wait()

    # Re-deliver the same msg_id while the first trigger is still in flight.
    task2 = asyncio.create_task(engine._on_message("chat1", "msg1", "hi again", "sender1"))
    await asyncio.sleep(0.05)  # let task2 run to its skip/return point

    # Only one trigger happened; the re-delivery was skipped, not blocked.
    assert len(backend.triggered) == 1
    assert task2.done()

    release.set()
    await task1
    await _drain(engine)

    assert len(backend.triggered) == 1  # still no duplicate
    assert engine.state.get_issue_id("msg1") == "iss-1"


async def test_engine_trigger_failure_releases_reservation_for_retry(tmp_path):
    """Defect 3 corollary: a failed trigger releases the msg_id reservation so a
    later retry can re-trigger (instead of being permanently deduped)."""
    attempts = 0

    class FailOnceBackend(FakeBackend):
        async def trigger_agent(self, agent_id, text) -> TriggerResult:
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise RuntimeError("transient trigger failure")
            return TriggerResult(issue_id="iss-1", created_at=None)

    backend = FailOnceBackend(reply=None)
    engine = _engine(tmp_path, backend=backend, poll_timeout=0.05)

    # First attempt fails -> reservation released.
    await engine._on_message("chat1", "msg1", "hi", "sender1")
    await _drain(engine)
    assert attempts == 1
    assert not engine.state.has_msg("msg1")  # released -> retry allowed

    # Second attempt (same msg_id) must be allowed to re-trigger.
    await engine._on_message("chat1", "msg1", "hi", "sender1")
    await _drain(engine)
    assert attempts == 2
    assert engine.state.get_issue_id("msg1") == "iss-1"

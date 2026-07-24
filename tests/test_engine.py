"""Tests for the bridge engine (M1-C).

Drives the engine with a fake channel and a fake backend (no real Feishu, no
real multica) and a real :class:`StateStore` / :class:`Router` to verify the
end-to-end flow: inbound -> trigger -> poll -> reply, plus dedup and the
no-route / empty-message guards.
"""

from __future__ import annotations

import asyncio
import inspect

from hermes_feishu.backend.base import Backend
from hermes_feishu.channel.base import Channel
from hermes_feishu.config import AgentRoute, Settings
from hermes_feishu.engine import Engine
from hermes_feishu.router import Router
from hermes_feishu.state import StateStore

# --- fakes -----------------------------------------------------------------


class FakeChannel(Channel):
    """Channel that records outbound replies and lets tests feed inbound msgs."""

    name = "fake"

    def __init__(self) -> None:
        self._handler = None
        self.sent: list[tuple[str, str, dict | None]] = []
        self.started = False

    async def start(self) -> None:
        self.started = True

    async def stop(self) -> None:
        self.started = False

    async def on_message(self, handler) -> None:
        self._handler = handler

    async def send_reply(self, chat_id: str, text: str, card: dict | None = None) -> None:
        self.sent.append((chat_id, text, card))

    async def feed(self, chat_id: str, msg_id: str, text: str, sender_id: str) -> None:
        """Simulate an inbound message by invoking the registered handler."""
        if self._handler is None:
            return
        result = self._handler(chat_id, msg_id, text, sender_id)
        if inspect.isawaitable(result):
            await result


class FakeBackend(Backend):
    """Backend that records triggers and serves queued replies per issue."""

    name = "fake"

    def __init__(self) -> None:
        self.triggered: list[tuple[str, str]] = []
        self.replies: dict[str, list[str]] = {}
        self.cursors: dict[str, str] = {}
        self._n = 0

    async def trigger_agent(self, agent_id: str, text: str) -> str:
        self.triggered.append((agent_id, text))
        self._n += 1
        return f"issue-{self._n}"

    async def await_reply(self, issue_id: str, since: str | None = None) -> str | None:
        queue = self.replies.get(issue_id)
        if queue:
            reply = queue.pop(0)
            self.cursors[issue_id] = f"cursor-after-{issue_id}"
            return reply
        return None

    def get_cursor(self, issue_id: str) -> str | None:
        return self.cursors.get(issue_id)


def _build_engine(tmp_path, *, routes=None, feishu_app_id="app1"):
    channel = FakeChannel()
    backend = FakeBackend()
    router = Router(routes or [])
    state = StateStore(tmp_path)
    engine = Engine(
        Settings(state_dir=str(tmp_path)),
        channel,
        backend,
        router=router,
        state=state,
        feishu_app_id=feishu_app_id,
        poll_interval=0.001,
    )
    return engine, channel, backend, state


# --- end-to-end ------------------------------------------------------------


async def test_end_to_end_trigger_poll_reply(tmp_path):
    engine, channel, backend, state = _build_engine(
        tmp_path, routes=[AgentRoute(feishu_app_id="app1", multica_agent_id="agent-uuid")]
    )
    await engine.start()
    backend.replies["issue-1"] = ["这是 agent 的回复"]

    await channel.feed("chat1", "msg1", "你好", "ou_user")
    await _drain(engine)

    assert backend.triggered == [("agent-uuid", "你好")]
    assert channel.sent == [("chat1", "这是 agent 的回复", None)]
    assert await state.is_replied("msg1") is True
    # cursor mirrored from the backend into durable state
    assert await state.get_cursor("issue-1") == "cursor-after-issue-1"
    await engine.stop()


async def test_duplicate_message_after_reply_does_not_resend(tmp_path):
    engine, channel, backend, _state = _build_engine(
        tmp_path, routes=[AgentRoute(feishu_app_id="app1", multica_agent_id="agent-uuid")]
    )
    await engine.start()
    backend.replies["issue-1"] = ["回复"]

    await channel.feed("chat1", "msg1", "你好", "ou_user")
    await _drain(engine)
    assert len(channel.sent) == 1

    # Same feishu msg_id arrives again -> already replied, no re-trigger / re-send.
    await channel.feed("chat1", "msg1", "你好", "ou_user")
    assert len(backend.triggered) == 1
    assert len(channel.sent) == 1
    await engine.stop()


async def test_duplicate_message_before_reply_does_not_create_second_issue(tmp_path):
    engine, channel, backend, _ = _build_engine(
        tmp_path, routes=[AgentRoute(feishu_app_id="app1", multica_agent_id="agent-uuid")]
    )
    await engine.start()
    # No reply queued -> the poller keeps waiting.
    await channel.feed("chat1", "msg1", "你好", "ou_user")
    await channel.feed("chat1", "msg1", "你好", "ou_user")  # duplicate before reply

    assert len(backend.triggered) == 1  # only one issue created
    assert len(engine._active_polls) == 1  # only one poller for that issue
    await engine.stop()


async def test_no_route_sends_notice_and_does_not_trigger(tmp_path):
    engine, channel, backend, _ = _build_engine(tmp_path, routes=[])  # no routes
    await engine.start()
    await channel.feed("chat1", "msg1", "你好", "ou_user")

    assert len(backend.triggered) == 0
    assert len(channel.sent) == 1
    assert "未配置" in channel.sent[0][1]
    await engine.stop()


async def test_whitelist_rejects_unlisted_sender(tmp_path):
    engine, channel, backend, _ = _build_engine(
        tmp_path,
        routes=[
            AgentRoute(
                feishu_app_id="app1",
                multica_agent_id="agent-uuid",
                allowed_users=["ou_alice"],
            )
        ],
    )
    await engine.start()
    await channel.feed("chat1", "msg1", "你好", "ou_eve")  # not whitelisted

    assert len(backend.triggered) == 0
    assert "未配置" in channel.sent[0][1]
    await engine.stop()


async def test_empty_message_is_ignored(tmp_path):
    engine, channel, backend, _ = _build_engine(
        tmp_path, routes=[AgentRoute(feishu_app_id="app1", multica_agent_id="agent-uuid")]
    )
    await engine.start()
    await channel.feed("chat1", "msg1", "   ", "ou_user")

    assert len(backend.triggered) == 0
    assert len(channel.sent) == 0
    await engine.stop()


async def test_single_route_fallback_when_no_bound_app(tmp_path):
    # No bound app id -> engine falls back to the single configured route.
    engine, channel, backend, _ = _build_engine(
        tmp_path,
        routes=[AgentRoute(feishu_app_id="appX", multica_agent_id="agent-uuid")],
        feishu_app_id="",
    )
    await engine.start()
    backend.replies["issue-1"] = ["ok"]
    await channel.feed("chat1", "msg1", "你好", "ou_user")
    await _drain(engine)

    assert backend.triggered == [("agent-uuid", "你好")]
    assert channel.sent == [("chat1", "ok", None)]
    await engine.stop()


# --- StateStore ------------------------------------------------------------


async def test_state_store_roundtrip(tmp_path):
    state = StateStore(tmp_path)
    assert await state.get_issue_id("msg1") is None
    await state.remember_issue("msg1", "issue-1")
    assert await state.get_issue_id("msg1") == "issue-1"
    assert await state.is_replied("msg1") is False
    assert await state.get_cursor("issue-1") is None
    await state.set_cursor("issue-1", "2026-07-24T08:00:00Z")
    assert await state.get_cursor("issue-1") == "2026-07-24T08:00:00Z"
    await state.mark_replied("msg1")
    assert await state.is_replied("msg1") is True


async def test_state_store_persists_across_instances(tmp_path):
    state1 = StateStore(tmp_path)
    await state1.remember_issue("msg1", "issue-1")
    await state1.mark_replied("msg1")
    await state1.set_cursor("issue-1", "ts")

    state2 = StateStore(tmp_path)  # reloads from disk
    assert await state2.get_issue_id("msg1") == "issue-1"
    assert await state2.is_replied("msg1") is True
    assert await state2.get_cursor("issue-1") == "ts"


# --- helpers ---------------------------------------------------------------


async def _drain(engine: Engine) -> None:
    """Wait for all spawned poll tasks to finish."""
    if engine._tasks:
        await asyncio.gather(*list(engine._tasks), return_exceptions=True)

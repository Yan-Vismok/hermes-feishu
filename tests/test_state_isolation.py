"""Per-agent state isolation + concurrency safety (M2-B / KAP-22).

M2-A wires one ``BridgeState`` per Feishu app under ``state/<app_id>/`` (see
``__main__.build_engines``). These tests pin the M2-B acceptance criteria:

* the **same** Feishu ``msg_id`` sent to two different apps creates two separate
  issues (no cross-app dedup);
* each app's state (msg->issue map, poll cursors) lives in its own directory and
  reloads independently from disk;
* an issue/cursor created by one app never appears in another app's state;
* concurrent inbound messages to a single engine all persist (no lost updates
  from interleaved ``_save`` calls);
* ``build_engines`` assigns disjoint per-app state directories.

Uses real ``Engine`` + ``BridgeState`` with fake channel/backend so the
isolation is exercised without touching real Feishu/Multica boundaries.
"""

from __future__ import annotations

import asyncio

from hermes_feishu.backend.base import Backend, Reply, TriggerResult
from hermes_feishu.channel.base import Channel
from hermes_feishu.config import AgentRoute, Settings
from hermes_feishu.engine import Engine
from hermes_feishu.router import Router
from hermes_feishu.state import BridgeState, load_json, save_json


class _FakeChannel(Channel):
    """In-memory channel that records send_reply calls and exposes app_id."""

    name = "fake"

    def __init__(self, app_id: str) -> None:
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


class _FakeBackend(Backend):
    """In-memory backend returning a fresh issue id per trigger.

    ``trigger_agent`` yields once (``await asyncio.sleep(0)``) so concurrent
    ``_on_message`` calls interleave at the trigger boundary - this is what
    stresses the reservation / commit / persist path under concurrency.
    """

    name = "fake"

    def __init__(self, *, issue_prefix: str = "iss", reply: str | None = None) -> None:
        self.issue_prefix = issue_prefix
        self.reply = reply
        self.triggered: list[tuple] = []
        self._n = 0

    async def trigger_agent(self, agent_id, text) -> TriggerResult:
        self._n += 1
        issue_id = f"{self.issue_prefix}-{self._n}"
        self.triggered.append((agent_id, text, issue_id))
        await asyncio.sleep(0)  # yield to expose concurrency
        return TriggerResult(issue_id=issue_id, created_at=None)

    async def await_reply(self, issue_id, since=None) -> Reply | None:
        if self.reply is None:
            return None
        return Reply(content=self.reply, created_at=None)


def _make_engine(tmp_path, app_id: str, backend: Backend) -> Engine:
    """One engine wired to its own per-app BridgeState (mirrors M2-A wiring)."""
    state = BridgeState(tmp_path / app_id)
    channel = _FakeChannel(app_id)
    router = Router([AgentRoute(feishu_app_id=app_id, multica_agent_id=f"agent-{app_id}")])
    return Engine(
        Settings(),
        channel,
        backend,
        router,
        state=state,
        poll_interval=0.01,
        poll_timeout=0.05,
    )


async def _drain(engine: Engine) -> None:
    tasks = list(engine._tasks)
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)
    await asyncio.sleep(0)


# --- per-app isolation ------------------------------------------------------


async def test_same_msg_id_to_two_apps_creates_separate_issues(tmp_path):
    """The same Feishu msg_id sent to two apps must NOT be cross-deduped: each
    app creates its own issue. (M1 dedup is per-app, not global.)"""
    eng_a = _make_engine(tmp_path, "cli_a", _FakeBackend(issue_prefix="iss-a"))
    eng_b = _make_engine(tmp_path, "cli_b", _FakeBackend(issue_prefix="iss-b"))

    await eng_a._on_message("chat_a", "om_dup", "hi", "s")
    await eng_b._on_message("chat_b", "om_dup", "hi", "s")
    await _drain(eng_a)
    await _drain(eng_b)

    issue_a = eng_a.state.get_issue_id("om_dup")
    issue_b = eng_b.state.get_issue_id("om_dup")
    assert issue_a and issue_b
    assert issue_a != issue_b  # two separate issues, not deduped across apps
    assert eng_a.state.get_issue_id("om_dup") == issue_a
    assert eng_b.state.get_issue_id("om_dup") == issue_b


async def test_state_dirs_are_disjoint_per_app(tmp_path):
    """Each engine's BridgeState points at its own ``state/<app_id>/`` path."""
    eng_a = _make_engine(tmp_path, "cli_a", _FakeBackend())
    eng_b = _make_engine(tmp_path, "cli_b", _FakeBackend())

    assert eng_a.state.dir != eng_b.state.dir
    assert eng_a.state.dir.name == "cli_a"
    assert eng_b.state.dir.name == "cli_b"
    assert eng_a.state.path != eng_b.state.path


async def test_persistence_reloads_per_app_independently(tmp_path):
    """A fresh BridgeState over app A's dir reloads only A's data; B's issue is
    absent, and vice versa."""
    eng_a = _make_engine(tmp_path, "cli_a", _FakeBackend(issue_prefix="iss-a"))
    eng_b = _make_engine(tmp_path, "cli_b", _FakeBackend(issue_prefix="iss-b"))

    await eng_a._on_message("chat_a", "om_a", "hi", "s")
    await eng_b._on_message("chat_b", "om_b", "hi", "s")
    await _drain(eng_a)
    await _drain(eng_b)

    reload_a = BridgeState(tmp_path / "cli_a")
    reload_b = BridgeState(tmp_path / "cli_b")
    assert reload_a.get_issue_id("om_a") == eng_a.state.get_issue_id("om_a")
    assert reload_b.get_issue_id("om_b") == eng_b.state.get_issue_id("om_b")
    # cross-app isolation on reload
    assert reload_a.get_issue_id("om_b") is None
    assert reload_b.get_issue_id("om_a") is None


async def test_cross_engine_cursor_isolation(tmp_path):
    """An issue cursor created by app A must not appear in app B's state."""
    eng_a = _make_engine(tmp_path, "cli_a", _FakeBackend(issue_prefix="iss-a"))
    eng_b = _make_engine(tmp_path, "cli_b", _FakeBackend(issue_prefix="iss-b"))

    await eng_a._on_message("chat_a", "om_a", "hi", "s")
    await _drain(eng_a)

    issue_a = eng_a.state.get_issue_id("om_a")
    assert issue_a is not None
    # the trigger seeds a cursor for issue_a in app A's state
    assert eng_a.state.get_cursor(issue_a) is not None
    # ...and it does not leak into app B's state
    assert eng_b.state.get_cursor(issue_a) is None


# --- concurrency safety -----------------------------------------------------


async def test_concurrent_messages_one_engine_all_persisted(tmp_path):
    """Many inbound messages handled concurrently by one engine must all
    persist - no lost updates from interleaved ``_save`` calls, no duplicates."""
    backend = _FakeBackend(issue_prefix="iss")
    engine = _make_engine(tmp_path, "cli_a", backend)
    msg_ids = [f"om_{i}" for i in range(8)]

    # drive all concurrently; trigger_agent yields, so they interleave
    await asyncio.gather(*(engine._on_message("chat", m, "hi", "s") for m in msg_ids))
    await _drain(engine)

    assert len(backend.triggered) == 8  # every message triggered exactly once
    reload = BridgeState(tmp_path / "cli_a")  # reload from disk
    persisted = {reload.get_issue_id(m) for m in msg_ids}
    assert len(persisted) == 8  # 8 distinct issues, all persisted
    assert all(persisted)  # none lost


async def test_concurrent_same_msg_id_one_engine_dedups(tmp_path):
    """Concurrent re-delivery of the SAME msg_id to one engine creates exactly
    one issue (the M1-E reservation still holds under concurrency)."""
    backend = _FakeBackend(issue_prefix="iss")
    engine = _make_engine(tmp_path, "cli_a", backend)

    await asyncio.gather(*(engine._on_message("chat", "om_same", "hi", "s") for _ in range(6)))
    await _drain(engine)

    assert len(backend.triggered) == 1  # reserved before the yielding trigger
    assert engine.state.get_issue_id("om_same") is not None


# --- atomic persistence -----------------------------------------------------


def test_save_json_is_atomic_and_roundtrips(tmp_path):
    """save_json writes valid JSON that load_json reads back, and leaves no
    temp residue (temp file is replaced into place)."""
    f = tmp_path / "state" / "bridge_state.json"
    save_json(f, {"msg_to_issue": {"om_1": "iss-1"}, "cursors": {}})
    assert load_json(f) == {"msg_to_issue": {"om_1": "iss-1"}, "cursors": {}}
    # no leftover temp file in the state dir
    assert not list((tmp_path / "state").glob(".*.tmp"))


# --- build_engines wiring (complements M2-A test_assembly) ------------------


def test_build_engines_assigns_disjoint_state_dirs(tmp_path):
    """build_engines puts each engine's state in its own ``state/<app_id>/``
    directory (M2-A wiring that M2-B relies on for isolation)."""
    from hermes_feishu.__main__ import build_engines
    from hermes_feishu.config import resolve_routes

    settings = Settings(state_dir=str(tmp_path / "state"))
    routes = [
        AgentRoute(feishu_app_id="cli_a", multica_agent_id="agent-a"),
        AgentRoute(feishu_app_id="cli_b", multica_agent_id="agent-b"),
    ]
    env = {"FEISHU_APP_SECRET__cli_a": "sa", "FEISHU_APP_SECRET__cli_b": "sb"}
    live = [r for r in resolve_routes(routes, env) if r.has_secret]

    pairs = build_engines(settings, live)
    assert len(pairs) == 2
    dirs = {engine.state.dir for _, engine in pairs}
    assert len(dirs) == 2  # disjoint
    for r, engine in pairs:
        assert engine.state.dir == settings.state_path / r.feishu_app_id
        assert engine.state.path.name == "bridge_state.json"

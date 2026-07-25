"""Tests for multi-channel assembly + fault isolation (M2-A).

Verifies that ``__main__`` builds one independent (channel, engine) pair per
live route, that a fault in one engine is isolated so the others keep running,
and that the no-credentials path prints a dry-run summary listing every route.
The live Feishu/Multica boundaries are not exercised here - assembly uses real
``FeishuChannel`` objects (no connection at build time) and fault isolation
uses fake engines.
"""

from __future__ import annotations

import asyncio
import logging
from types import SimpleNamespace

import yaml

from hermes_feishu.config import AgentRoute, Settings, resolve_routes

# --- multi-channel assembly -----------------------------------------------


def test_build_engines_creates_one_engine_per_live_route(tmp_path):
    from hermes_feishu.__main__ import build_engines

    settings = Settings(state_dir=str(tmp_path / "state"))
    routes = [
        AgentRoute(feishu_app_id="cli_a", multica_agent_id="agent-a", name="a"),
        AgentRoute(feishu_app_id="cli_b", multica_agent_id="agent-b"),
    ]
    env = {
        "FEISHU_APP_SECRET__cli_a": "secret-a",
        "FEISHU_APP_SECRET__cli_b": "secret-b",
    }
    live = [r for r in resolve_routes(routes, env) if r.has_secret]

    pairs = build_engines(settings, live)

    assert len(pairs) == 2
    for r, engine in pairs:
        # each channel is wired to its own app credentials
        assert engine.channel.app_id == r.feishu_app_id
        assert engine.channel.app_secret == r.app_secret
        # each router is scoped to just this one route
        assert len(engine.router.routes()) == 1
        assert engine.router.resolve(r.feishu_app_id) is not None
        # state is isolated under a per-app subdirectory
        assert r.feishu_app_id in str(engine.state.dir)


def test_build_engines_skips_routes_without_secret(tmp_path):
    from hermes_feishu.__main__ import build_engines

    settings = Settings(state_dir=str(tmp_path / "state"))
    routes = [
        AgentRoute(feishu_app_id="cli_a", multica_agent_id="agent-a"),
        AgentRoute(feishu_app_id="cli_b", multica_agent_id="agent-b"),
    ]
    # only cli_a has a secret -> only it is live
    live = [r for r in resolve_routes(routes, {"FEISHU_APP_SECRET__cli_a": "sa"}) if r.has_secret]

    pairs = build_engines(settings, live)
    assert len(pairs) == 1
    assert pairs[0][0].feishu_app_id == "cli_a"


# --- fault isolation ------------------------------------------------------


class FakeEngine:
    """Minimal engine stand-in for ``run_engines`` / ``_run_engine``.

    ``start_raises`` makes ``start()`` raise (simulating a channel crash);
    ``start_delay`` keeps an engine "running" for a while so isolation can be
    observed (a failing peer must not abort it).
    """

    def __init__(
        self,
        name: str,
        *,
        start_raises: BaseException | None = None,
        start_delay: float = 0.0,
    ) -> None:
        self.name = name
        # mimic Engine.channel.app_id so _run_engine's log names the channel
        self.channel = SimpleNamespace(app_id=name)
        self._start_raises = start_raises
        self._start_delay = start_delay
        self.started = False
        self.stopped = False

    async def start(self) -> None:
        self.started = True
        if self._start_delay:
            await asyncio.sleep(self._start_delay)
        if self._start_raises is not None:
            raise self._start_raises

    async def stop(self) -> None:
        self.stopped = True


async def test_run_engines_isolates_start_failure_and_keeps_others_running(caplog):
    from hermes_feishu.__main__ import run_engines

    ok = FakeEngine("ok", start_delay=0.05)  # stays running a moment
    bad = FakeEngine("bad", start_raises=RuntimeError("boom"))

    with caplog.at_level(logging.ERROR, logger="hermes_feishu.__main__"):
        await run_engines([bad, ok])  # must not raise

    # the failing channel crashed and was logged...
    assert bad.started
    assert any("crashed" in r.message and "bad" in r.message for r in caplog.records)
    # ...but the healthy channel still ran to completion and was stopped
    assert ok.started
    assert ok.stopped
    # the failed channel is still best-effort stopped
    assert bad.stopped


async def test_run_engines_stops_all_on_completion():
    from hermes_feishu.__main__ import run_engines

    a = FakeEngine("a")
    b = FakeEngine("b")
    await run_engines([a, b])
    assert a.started and a.stopped
    assert b.started and b.stopped


async def test_run_engines_graceful_shutdown_stops_all():
    from hermes_feishu.__main__ import run_engines

    long_running = FakeEngine("long", start_delay=10.0)
    task = asyncio.create_task(run_engines([long_running]))
    # wait until the engine has actually started before signalling shutdown
    for _ in range(100):
        if long_running.started:
            break
        await asyncio.sleep(0.01)
    assert long_running.started

    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass

    assert long_running.stopped


# --- dry-run summary ------------------------------------------------------


async def test_run_dry_run_lists_all_routes_when_no_secrets(tmp_path, caplog):
    from hermes_feishu.__main__ import run

    agents = tmp_path / "agents.yaml"
    agents.write_text(
        yaml.safe_dump(
            {
                "agents": [
                    {
                        "feishu_app_id": "cli_dry_a",
                        "multica_agent_id": "agent-a",
                        "name": "a",
                    },
                    {"feishu_app_id": "cli_dry_b", "multica_agent_id": "agent-b"},
                ]
            }
        ),
        encoding="utf-8",
    )
    settings = Settings(
        agents_file=str(agents),
        state_dir=str(tmp_path / "state"),
    )

    with caplog.at_level(logging.INFO, logger="hermes_feishu.__main__"):
        await run(settings, env={})  # no secrets -> dry-run, must not raise

    text = caplog.text
    assert "dry-run" in text
    assert "cli_dry_a" in text
    assert "cli_dry_b" in text
    # both routes listed, each with its secret-missing status
    assert text.count("secret: MISSING") >= 2


async def test_run_live_mode_starts_engines_for_routes_with_secrets(tmp_path, monkeypatch):
    """With a secret set, run() enters live mode and drives run_engines.

    ``run_engines`` is replaced with a stub that records the engines built by
    ``build_engines`` so we assert the wiring without touching real Feishu/Multica.
    """
    from hermes_feishu import __main__ as main_mod

    agents = tmp_path / "agents.yaml"
    agents.write_text(
        yaml.safe_dump(
            {
                "agents": [
                    {"feishu_app_id": "cli_live_a", "multica_agent_id": "agent-a"},
                    {"feishu_app_id": "cli_live_b", "multica_agent_id": "agent-b"},
                ]
            }
        ),
        encoding="utf-8",
    )
    settings = Settings(
        agents_file=str(agents),
        state_dir=str(tmp_path / "state"),
    )
    env = {
        "FEISHU_APP_SECRET__cli_live_a": "sa",
        "FEISHU_APP_SECRET__cli_live_b": "sb",
    }

    captured: list = []

    async def fake_run_engines(engines):
        captured.extend(engines)

    monkeypatch.setattr(main_mod, "run_engines", fake_run_engines)

    await main_mod.run(settings, env=env)

    # one engine per live route, each wired to its own app
    assert len(captured) == 2
    app_ids = {e.channel.app_id for e in captured}
    assert app_ids == {"cli_live_a", "cli_live_b"}

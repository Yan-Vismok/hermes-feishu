"""Package entry point: ``python -m hermes_feishu``.

Boots the bridge in **multi-app mode**: one (channel, engine) pair per route in
``config/agents.yaml``, each wired to its own Feishu app (secret per app from
the environment) and Multica agent. All pairs start and stop concurrently; a
fault in one pair is isolated so the others keep running.

Without any resolved app secret it loads the config and prints a dry-run
summary listing the N routes, so the scaffold stays runnable in any environment
(the live loop needs real Feishu apps and a local ``multica login``).
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Mapping
from typing import TYPE_CHECKING

from .config import ResolvedRoute, Settings, get_settings, load_agent_routes, resolve_routes
from .log import setup_logging

if TYPE_CHECKING:
    # Engine is imported only for type hints to avoid pulling the live-mode
    # adapters (and the cli <-> __main__ import cycle) into the dry-run path.
    from .engine import Engine

logger = logging.getLogger(__name__)


async def main() -> None:
    """Load config and either run the bridge or print a dry-run summary."""
    settings = get_settings()
    setup_logging(settings.log_level)
    await run(settings)


async def run(
    settings: Settings,
    env: Mapping[str, str] | None = None,
) -> None:
    """Resolve per-app routes and run live, or print a dry-run summary.

    Pass ``env`` to resolve app secrets against an explicit mapping (tests);
    defaults to the process environment.
    """
    routes = load_agent_routes(settings.agents_file)
    resolved = resolve_routes(routes, env)
    live = [r for r in resolved if r.has_secret]

    if not live:
        _print_dry_run_summary(settings, resolved)
        return

    pairs = build_engines(settings, live)
    logger.info("Hermes-Feishu bridge starting (live mode): %d channel(s)", len(pairs))
    for r, _ in pairs:
        label = f" ({r.name})" if r.name else ""
        logger.info("  - %s -> %s%s", r.feishu_app_id, r.multica_agent_id, label)

    engines = [engine for _, engine in pairs]
    await run_engines(engines)


def build_engines(
    settings: Settings,
    live: list[ResolvedRoute],
) -> list[tuple[ResolvedRoute, Engine]]:
    """Build one independent (channel, engine) pair per live resolved route.

    Each pair gets its own ``FeishuChannel`` (one WS long connection per app),
    ``MulticaBackend``, single-route ``Router``, and a per-app ``BridgeState``
    subdirectory for isolation. Imports are lazy to keep the no-creds path light
    and avoid a ``cli`` <-> ``__main__`` import cycle (``cli`` imports this
    module's :func:`main`).
    """
    from .backend.multica import MulticaBackend
    from .channel.feishu import FeishuChannel
    from .cli import MulticaCli
    from .engine import Engine
    from .router import Router
    from .state import BridgeState

    cli = MulticaCli(settings.multica_bin)
    pairs: list[tuple[ResolvedRoute, Engine]] = []
    for r in live:
        # Per-app state subdir: isolates dedup/cursors and temp files so one
        # app's state never contends with or corrupts another's.
        app_state_dir = settings.state_path / r.feishu_app_id
        channel = FeishuChannel(r.feishu_app_id, r.app_secret)
        backend = MulticaBackend(cli, app_state_dir)
        router = Router([r.route])
        state = BridgeState(app_state_dir)
        engine = Engine(settings, channel, backend, router, state=state)
        pairs.append((r, engine))
    return pairs


async def run_engines(engines: list[Engine]) -> None:
    """Run all engines concurrently with per-engine fault isolation.

    A start/runtime exception in one engine is logged and does not propagate;
    the others keep running. Returns when every engine has stopped (normal
    shutdown) or all have failed - the bridge stays alive as long as at least
    one engine is running. On a shutdown signal the gather is cancelled and
    every engine is stopped best-effort.
    """
    if not engines:
        return
    try:
        await asyncio.gather(*(_run_engine(e) for e in engines))
    except (KeyboardInterrupt, asyncio.CancelledError):
        logger.info("Hermes-Feishu bridge stopping (signal)")
    finally:
        await asyncio.gather(*(e.stop() for e in engines), return_exceptions=True)
        logger.info("Hermes-Feishu bridge stopped")


async def _run_engine(engine: Engine) -> None:
    """Run one engine until it stops; isolate faults.

    Non-cancel exceptions are logged and swallowed so a single channel crash
    does not tear down the whole bridge. ``CancelledError`` is re-raised so a
    shutdown signal propagates to :func:`run_engines`.
    """
    try:
        await engine.start()
    except asyncio.CancelledError:
        raise
    except Exception:
        channel = getattr(engine, "channel", None)
        app_id = getattr(channel, "app_id", "?")
        logger.exception("Hermes-Feishu: channel %s crashed; isolating fault", app_id)


def _print_dry_run_summary(
    settings: Settings,
    resolved: list[ResolvedRoute],
) -> None:
    logger.info("Hermes-Feishu bridge (dry-run: no FEISHU_APP_SECRET__<APP_ID> resolved)")
    logger.info("  MULTICA_BIN   : %s", settings.multica_bin)
    logger.info("  LOG_LEVEL     : %s", settings.log_level)
    logger.info("  STATE_DIR     : %s", settings.state_dir)
    logger.info("  agent routes  : %d", len(resolved))
    for r in resolved:
        status = "secret: OK" if r.has_secret else "secret: MISSING"
        label = f" ({r.name})" if r.name else ""
        logger.info(
            "    - %s -> %s%s [%s]",
            r.feishu_app_id,
            r.multica_agent_id,
            label,
            status,
        )
    logger.info("Set FEISHU_APP_SECRET__<APP_ID> per app and run `multica login` to start.")


if __name__ == "__main__":
    asyncio.run(main())

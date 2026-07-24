"""Package entry point: ``python -m hermes_feishu``.

Boots the bridge: load config -> build FeishuChannel + MulticaBackend -> build
Engine -> ``engine.start()`` (which starts the channel). The process then runs
until interrupted.

Real end-to-end operation requires Feishu app credentials
(``FEISHU_APP_ID`` / ``FEISHU_APP_SECRET``) and a logged-in ``multica`` CLI on
the host; that wiring is exercised in M1-D. Without credentials the channel
refuses to start with a clear error.
"""

from __future__ import annotations

import asyncio
import logging

from .backend.multica import MulticaBackend
from .channel.feishu import FeishuChannel
from .config import get_settings, load_agent_routes
from .engine import Engine
from .log import setup_logging
from .router import Router
from .state import StateStore

logger = logging.getLogger(__name__)


async def main() -> None:
    """Load config, wire the engine, and run until interrupted."""
    settings = get_settings()
    setup_logging(settings.log_level)
    routes = load_agent_routes(settings.agents_file)

    logger.info("Hermes-Feishu bridge starting (M1-C)")
    logger.info("  FEISHU_APP_ID : %s", settings.feishu_app_id or "(unset)")
    logger.info("  MULTICA_BIN   : %s", settings.multica_bin)
    logger.info("  LOG_LEVEL     : %s", settings.log_level)
    logger.info("  STATE_DIR     : %s", settings.state_dir)
    logger.info("  agent routes  : %d", len(routes))
    for r in routes:
        logger.info(
            "    - %s -> %s%s",
            r.feishu_app_id,
            r.multica_agent_id,
            f" ({r.name})" if r.name else "",
        )

    channel = FeishuChannel(settings.feishu_app_id, settings.feishu_app_secret)
    backend = MulticaBackend(multica_bin=settings.multica_bin)
    if not backend.is_available():
        logger.warning(
            "multica CLI not found on PATH (%s) - trigger/poll will fail", settings.multica_bin
        )
    router = Router(routes)
    state = StateStore(settings.state_dir)
    engine = Engine(
        settings,
        channel,
        backend,
        router=router,
        state=state,
        feishu_app_id=settings.feishu_app_id,
    )

    try:
        await engine.start()
    except ValueError as exc:
        logger.error("Cannot start bridge: %s", exc)
        logger.error(
            "Set FEISHU_APP_ID / FEISHU_APP_SECRET in .env (see .env.example). "
            "Real E2E wiring is part of M1-D."
        )
        return

    try:
        await asyncio.Event().wait()  # run until interrupted / cancelled
    except asyncio.CancelledError:
        pass
    finally:
        try:
            await engine.stop()
        except Exception:
            logger.debug("engine.stop() raised during shutdown", exc_info=True)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass

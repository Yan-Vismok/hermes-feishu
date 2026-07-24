"""Package entry point: ``python -m hermes_feishu``.

Boots the bridge. With Feishu credentials configured it wires the Feishu
channel + Multica backend + engine and runs the long-lived message loop.
Without credentials it loads the config and prints a summary so the scaffold
stays runnable in any environment (the live loop needs a real Feishu app and a
local ``multica login`` - see M1-D).
"""

from __future__ import annotations

import asyncio
import logging

from .config import get_settings, load_agent_routes
from .log import setup_logging

logger = logging.getLogger(__name__)


async def main() -> None:
    """Load config and either run the bridge or print a dry-run summary."""
    settings = get_settings()
    setup_logging(settings.log_level)
    routes = load_agent_routes(settings.agents_file)

    if not settings.feishu_app_id or not settings.feishu_app_secret:
        _print_dry_run_summary(settings, routes)
        return

    # Lazy imports: keeps the no-creds path light and avoids a cli <-> __main__
    # import cycle (cli imports this module's main()).
    from .backend.multica import MulticaBackend
    from .channel.feishu import FeishuChannel
    from .cli import MulticaCli
    from .engine import Engine
    from .router import Router

    channel = FeishuChannel(settings.feishu_app_id, settings.feishu_app_secret)
    backend = MulticaBackend(MulticaCli(settings.multica_bin), settings.state_path)
    router = Router(routes)
    engine = Engine(settings, channel, backend, router)

    logger.info("Hermes-Feishu bridge starting (live mode)")
    logger.info("  FEISHU_APP_ID : %s", settings.feishu_app_id)
    logger.info("  MULTICA_BIN   : %s", settings.multica_bin)
    logger.info("  agent routes  : %d", len(routes))

    try:
        await engine.start()
    except (KeyboardInterrupt, asyncio.CancelledError):
        logger.info("Hermes-Feishu bridge stopping (signal)")
    finally:
        await engine.stop()


def _print_dry_run_summary(settings, routes) -> None:
    logger.info("Hermes-Feishu bridge (dry-run: FEISHU_APP_ID/SECRET not set)")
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
    logger.info("Set FEISHU_APP_ID/SECRET and run `multica login` to start the live bridge.")


if __name__ == "__main__":
    asyncio.run(main())

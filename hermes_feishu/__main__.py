"""Package entry point: ``python -m hermes_feishu``.

Boots the application by loading configuration and handing control to the
engine. The engine itself is a placeholder until M1-C; for now we load the
config and print a summary so the scaffold is runnable end-to-end.
"""

from __future__ import annotations

import asyncio
import logging

from .config import get_settings, load_agent_routes
from .log import setup_logging

logger = logging.getLogger(__name__)


async def main() -> None:
    """Load config, print a placeholder summary, then return.

    The long-running message loop is introduced with the engine in M1-C.
    """
    settings = get_settings()
    setup_logging(settings.log_level)
    routes = load_agent_routes(settings.agents_file)

    logger.info("Hermes-Feishu bridge starting (M1-A scaffold)")
    logger.info("  FEISHU_APP_ID : %s", settings.feishu_app_id or "(unset)")
    logger.info("  MULTICA_BIN   : %s", settings.multica_bin)
    logger.info("  LOG_LEVEL     : %s", settings.log_level)
    logger.info("  STATE_DIR     : %s", settings.state_dir)
    logger.info("  agent routes  : %d", len(routes))
    for r in routes:
        logger.info("    - %s -> %s%s", r.feishu_app_id, r.multica_agent_id, f" ({r.name})" if r.name else "")

    logger.info("Engine not yet wired (M1-C). Scaffold bootstrap complete.")


if __name__ == "__main__":
    asyncio.run(main())
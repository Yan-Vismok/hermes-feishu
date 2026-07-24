"""模块入口：``python -m hermes_feishu``。

加载配置并打印占位信息；消息引擎在 M1-C 填充。
"""
from __future__ import annotations

import asyncio

from .config import get_settings
from .log import get_logger


async def main() -> None:
    """加载配置并打印启动占位信息。"""
    settings = get_settings()
    logger = get_logger(settings.log_level)

    logger.info("Hermes-Feishu 启动中（M1-A 脚手架占位）")
    logger.info("FEISHU_APP_ID=%s", settings.feishu_app_id or "(未配置)")
    logger.info("MULTICA_BIN=%s", settings.multica_bin)
    logger.info("STATE_DIR=%s", settings.state_dir)

    routes = settings.load_routes()
    logger.info("路由表 agents.yaml 已加载：%d 条", len(routes))

    logger.info("引擎尚未接入（见 M1-C）")


if __name__ == "__main__":
    asyncio.run(main())

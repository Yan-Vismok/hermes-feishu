"""日志配置。

提供统一命名的 logger 与控制台格式化输出。
"""
from __future__ import annotations

import logging
from logging import Logger

_LOGGER_NAME = "hermes_feishu"


def get_logger(level: str = "INFO", name: str = _LOGGER_NAME) -> Logger:
    """返回配置好的 logger。

    多次调用不会重复添加 handler。``level`` 不区分大小写。
    """
    logger = logging.getLogger(name)
    if not logger.handlers:
        handler = logging.StreamHandler()
        formatter = logging.Formatter(
            "%(asctime)s | %(levelname)-7s | %(name)s | %(message)s"
        )
        handler.setFormatter(formatter)
        logger.addHandler(handler)
    logger.setLevel(level.upper())
    return logger

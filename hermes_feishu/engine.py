"""核心引擎。

负责协调 channel（飞书适配）与 backend（Multica 桥接）之间的消息流转，
是 Hermes 的中枢。M1-C 填充实现。
"""
from __future__ import annotations


class Engine:
    """消息流转中枢（M1-C 实现）。"""

    async def run(self) -> None:
        """启动引擎主循环。"""
        raise NotImplementedError("Engine 在 M1-C 实现")

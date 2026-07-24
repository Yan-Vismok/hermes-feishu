"""状态持久化。

把对话/会话状态以 JSON 持久化到 ``STATE_DIR``（默认 ``./state``），
供引擎在重启后恢复。M1-C 接入实际使用。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any


class StateStore:
    """基于 JSON 文件的状态存储（M1-C 实现）。"""

    def __init__(self, state_dir: str) -> None:
        self._dir = Path(state_dir)

    async def load(self, key: str) -> Any:
        """读取指定 key 的状态。"""
        raise NotImplementedError("StateStore 在 M1-C 实现")

    async def save(self, key: str, value: Any) -> None:
        """写入指定 key 的状态。"""
        raise NotImplementedError("StateStore 在 M1-C 实现")

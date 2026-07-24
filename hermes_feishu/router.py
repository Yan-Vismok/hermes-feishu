"""消息路由。

根据飞书应用 ID 将消息路由到对应的 Multica agent。路由表来自
``config/agents.yaml``（见 :mod:`hermes_feishu.config`）。

实际路由逻辑在 M1-B/M1-C 接入引擎时启用。
"""
from __future__ import annotations

from typing import Dict, List, Optional

from .config import AgentRoute


class Router:
    """feishu_app_id -> multica_agent_id 路由器。"""

    def __init__(self, routes: List[AgentRoute]) -> None:
        self._routes: Dict[str, str] = {
            r.feishu_app_id: r.multica_agent_id for r in routes
        }

    def resolve(self, feishu_app_id: str) -> Optional[str]:
        """返回飞书应用对应的 Multica agent ID；未配置时返回 None。"""
        return self._routes.get(feishu_app_id)

    def __len__(self) -> int:
        return len(self._routes)

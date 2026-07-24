"""应用配置加载。

使用 pydantic-settings 从环境变量加载运行期配置（密钥、路径等），并读取
``config/agents.yaml`` 路由表（feishu_app_id -> multica_agent_id）。

真实密钥只通过环境变量注入，绝不入库；``.env.example`` 仅为占位。
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import List

import yaml
from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

# 仓库根目录：本文件位于 hermes_feishu/config.py，根目录为其上两级。
PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_AGENTS_YAML = PROJECT_ROOT / "config" / "agents.yaml"


class AgentRoute(BaseModel):
    """单条路由：一个飞书应用 -> 一个 Multica agent。"""

    feishu_app_id: str = Field(..., description="飞书应用 App ID")
    multica_agent_id: str = Field(..., description="对应的 Multica agent ID")


class Settings(BaseSettings):
    """运行期配置，全部来自环境变量（或本地 .env，但 .env 不入库）。"""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    feishu_app_id: str = Field(default="", description="飞书应用 App ID")
    feishu_app_secret: str = Field(default="", description="飞书应用 App Secret")
    multica_bin: str = Field(default="multica", description="multica 可执行文件路径或名称")
    log_level: str = Field(default="INFO", description="日志级别")
    state_dir: str = Field(default="./state", description="状态持久化目录")
    agents_yaml: str = Field(
        default=str(DEFAULT_AGENTS_YAML),
        description="路由表 agents.yaml 路径",
    )

    @property
    def state_path(self) -> Path:
        """状态持久化目录的 Path 对象。"""
        return Path(self.state_dir)

    def load_routes(self) -> List[AgentRoute]:
        """读取并解析 agents.yaml 路由表；文件缺失时返回空列表。"""
        path = Path(self.agents_yaml)
        if not path.is_file():
            return []
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        entries = data.get("agents") or []
        return [AgentRoute.model_validate(entry) for entry in entries]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """获取单例 Settings。"""
    return Settings()

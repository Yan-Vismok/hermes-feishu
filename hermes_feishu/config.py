"""Application configuration.

Runtime settings are loaded from environment variables (via pydantic-settings)
and the agent routing table from ``config/agents.yaml``. Real secrets never live
in the repository - they are injected through the environment or a local
``.env`` file that is git-ignored.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import BaseModel, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Repository root: .../hermes-feishu
PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_AGENTS_FILE = PROJECT_ROOT / "config" / "agents.yaml"


class AgentRoute(BaseModel):
    """A single Feishu app -> Multica agent mapping (loaded from agents.yaml)."""

    feishu_app_id: str
    multica_agent_id: str
    name: str | None = None
    # Optional sender whitelist (Feishu open_id / user_id / union_id). When empty
    # every sender is allowed; when set, only listed senders reach the agent.
    allowed_users: list[str] = Field(default_factory=list)


class Settings(BaseSettings):
    """Runtime settings loaded from environment variables / .env."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    feishu_app_id: str = ""
    feishu_app_secret: str = ""
    multica_bin: str = "multica"
    log_level: str = "INFO"
    state_dir: str = "./state"

    # Path to the agent routing table. Defaults to config/agents.yaml under the
    # project root but can be overridden via the environment.
    agents_file: str = str(DEFAULT_AGENTS_FILE)

    @field_validator("log_level")
    @classmethod
    def _normalize_log_level(cls, v: str) -> str:
        return v.upper()

    @property
    def state_path(self) -> Path:
        """Resolved state directory."""
        return Path(self.state_dir).resolve()


def load_agent_routes(path: str | Path | None = None) -> list[AgentRoute]:
    """Read and parse the agent routing table from a YAML file.

    Returns an empty list when the file is absent so the process can still boot
    in scaffold mode (engine wiring arrives in M1-C).
    """
    if path is None:
        path = get_settings().agents_file
    p = Path(path)
    if not p.is_absolute():
        p = PROJECT_ROOT / p
    if not p.exists():
        return []
    data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    raw = data.get("agents", []) if isinstance(data, dict) else []
    return [AgentRoute(**item) for item in raw]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Cached settings singleton."""
    return Settings()
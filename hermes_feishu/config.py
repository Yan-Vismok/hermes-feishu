"""Application configuration.

Runtime settings are loaded from environment variables (via pydantic-settings)
and the agent routing table from ``config/agents.yaml``. Real secrets never live
in the repository - they are injected through the environment or a local
``.env`` file that is git-ignored.

M2: credentials are **per Feishu app**. Each route in ``agents.yaml`` carries a
``feishu_app_id``; its secret is read from the environment variable
``FEISHU_APP_SECRET__<APP_ID>`` (so secrets stay out of the committed yaml).
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import yaml
from dotenv import load_dotenv
from pydantic import BaseModel, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Repository root: .../hermes-feishu
PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_AGENTS_FILE = PROJECT_ROOT / "config" / "agents.yaml"

# Per-app Feishu app secrets are read from env vars named
# ``FEISHU_APP_SECRET__<APP_ID>`` where ``<APP_ID>`` is the route's
# ``feishu_app_id`` (e.g. ``FEISHU_APP_SECRET__cli_a1b2c3``). The yaml never
# holds secrets; this keeps them out of the repository.
APP_SECRET_ENV_PREFIX = "FEISHU_APP_SECRET__"


class AgentRoute(BaseModel):
    """A single Feishu app -> Multica agent mapping (loaded from agents.yaml)."""

    feishu_app_id: str = Field(min_length=1)
    multica_agent_id: str = Field(min_length=1)
    name: str | None = None


@dataclass
class ResolvedRoute:
    """An :class:`AgentRoute` paired with its env-resolved Feishu app secret.

    ``app_secret`` is the empty string when no ``FEISHU_APP_SECRET__<APP_ID>``
    env var is set for the route; such routes are listed in the dry-run summary
    but not started in live mode.
    """

    route: AgentRoute
    app_secret: str

    @property
    def feishu_app_id(self) -> str:
        return self.route.feishu_app_id

    @property
    def multica_agent_id(self) -> str:
        return self.route.multica_agent_id

    @property
    def name(self) -> str | None:
        return self.route.name

    @property
    def has_secret(self) -> bool:
        return bool(self.app_secret)


class Settings(BaseSettings):
    """Runtime settings loaded from environment variables / .env."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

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


def app_secret_env_var(app_id: str) -> str:
    """Env var name holding the Feishu app secret for ``app_id``."""
    return f"{APP_SECRET_ENV_PREFIX}{app_id}"


def resolve_app_secret(
    app_id: str,
    env: Mapping[str, str] | None = None,
) -> str:
    """Return the Feishu app secret for ``app_id`` from the environment.

    Looks up ``FEISHU_APP_SECRET__<app_id>``. Returns ``""`` when unset (or
    blank) so callers can treat missing credentials uniformly. Pass ``env`` to
    resolve against an explicit mapping (used by tests); defaults to
    ``os.environ``.
    """
    source = env if env is not None else os.environ
    return source.get(app_secret_env_var(app_id), "") or ""


def load_agent_routes(path: str | Path | None = None) -> list[AgentRoute]:
    """Read and validate the agent routing table from a YAML file.

    Returns an empty list when the file is absent so the process can still boot
    in scaffold mode. Raises ``ValueError`` on duplicate ``feishu_app_id``
    entries (a misconfigured routing table).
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
    routes = [AgentRoute(**item) for item in raw]
    _validate_unique_app_ids(routes)
    return routes


def _validate_unique_app_ids(routes: list[AgentRoute]) -> None:
    """Raise ``ValueError`` if two routes share a ``feishu_app_id``."""
    seen: set[str] = set()
    for r in routes:
        if r.feishu_app_id in seen:
            raise ValueError(f"Duplicate feishu_app_id in agents config: {r.feishu_app_id}")
        seen.add(r.feishu_app_id)


def resolve_routes(
    routes: list[AgentRoute],
    env: Mapping[str, str] | None = None,
) -> list[ResolvedRoute]:
    """Pair each route with its env-resolved app secret (empty if unset).

    Order is preserved. Routes with an empty secret are still returned so the
    dry-run summary can list every configured route; callers filter by
    :attr:`ResolvedRoute.has_secret` for live mode.
    """
    return [
        ResolvedRoute(route=r, app_secret=resolve_app_secret(r.feishu_app_id, env)) for r in routes
    ]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Cached settings singleton.

    Loads a local ``.env`` into ``os.environ`` first (real env wins) so the
    per-app ``FEISHU_APP_SECRET__*`` vars are visible to :func:`resolve_app_secret`
    as well as to pydantic-settings.
    """
    load_dotenv(override=False)
    return Settings()

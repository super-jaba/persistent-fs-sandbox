"""Configuration for core's own tooling (Alembic, core scripts).

Not meant for other workspaces: apps configure their own database URL and pass it
to ``DatabaseSessionManager.from_url``.
"""

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

# packages/core/.env: src/core/_settings.py -> src/core -> src -> packages/core
ENV_FILE = Path(__file__).resolve().parents[2] / ".env"


class CoreSettings(BaseSettings):
    """Core tooling configuration, read from env vars and ``packages/core/.env``.

    Env vars take precedence over ``.env``.

    Attributes:
        database_url: Async SQLAlchemy URL of the database, from ``DATABASE_URL``,
            e.g. ``postgresql+asyncpg://app:app@localhost:5432/app``.
    """

    model_config = SettingsConfigDict(env_file=ENV_FILE, extra="ignore")

    database_url: str


@lru_cache
def get_core_settings() -> CoreSettings:
    """Return the process-wide core settings, loading them on first call.

    Returns:
        The cached ``CoreSettings`` instance.
    """
    return CoreSettings()  # pyright: ignore[reportCallIssue]

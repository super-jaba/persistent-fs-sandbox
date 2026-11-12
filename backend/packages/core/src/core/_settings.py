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
        DATABASE_URL: Async SQLAlchemy URL of the database, from ``DATABASE_URL``,
            e.g. ``postgresql+asyncpg://app:app@localhost:5432/app``.
        DATABASE_ENTRA_AUTH: Sign in with Microsoft Entra tokens instead of the
            URL's password, from ``DATABASE_ENTRA_AUTH`` (the migration job in Azure).
    """

    model_config = SettingsConfigDict(env_file=ENV_FILE, extra="ignore")

    DATABASE_URL: str
    DATABASE_ENTRA_AUTH: bool = False


@lru_cache
def get_core_settings() -> CoreSettings:
    """Return the process-wide core settings, loading them on first call.

    Returns:
        The cached ``CoreSettings`` instance.
    """
    return CoreSettings()  # pyright: ignore[reportCallIssue]

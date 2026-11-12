from functools import lru_cache
from pathlib import Path
from typing import Any

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from core.infra.azure import AzureConfig
from core.logs import LogLevel

# apps/api/.env: src/api/settings.py -> src/api -> src -> apps/api
ENV_FILE = Path(__file__).resolve().parents[2] / ".env"
# Values of API_LOG_LEVEL that mean "don't configure logging".
_LOGGING_DISABLED = frozenset({"NONE", "OFF"})


class Settings(BaseSettings):
    """API configuration, read from ``API_``-prefixed env vars and ``apps/api/.env``.

    Env vars take precedence over ``.env``. The file is located relative to this
    package, so the working directory the server starts from doesn't matter.

    Attributes:
        DEBUG: Serve the OpenAPI docs and auto-reload the server on code changes.
        CORS_ORIGINS: Origins allowed to make cross-origin requests. In env vars and
            ``.env``, give a JSON list, e.g. ``["http://localhost:3000"]``.
        HOST: Interface the server binds to.
        PORT: Port the server listens on.
        LOG_LEVEL: Root log level, or None to leave logging unconfigured. Set
            ``API_LOG_LEVEL=NONE`` (or ``OFF``) for None.
        DATABASE_URL: Async SQLAlchemy URL of the database, e.g.
            ``postgresql+asyncpg://app:app@localhost:5432/app``.
        DATABASE_ENTRA_AUTH: Sign in to the database with Microsoft Entra tokens
            instead of the URL's password (Azure Database for PostgreSQL). The URL's
            user is then the Entra principal's name, e.g. the managed identity's.
        JWT_SECRET: Key that signs and verifies access tokens (HS256).
        JWT_TTL_MINUTES: How long an access token stays valid.
        SANDBOX_AUTH_SECRET: Value the ``/internal`` routes require in the
            ``X-Sandbox-Auth`` header. In Azure the sandbox egress proxy adds it
            from the sandbox group secret ``sandbox-auth``, which must hold the same
            value.
        AZURE: Workspace storage and sandbox group, from ``API_AZURE__``-prefixed
            env vars (e.g. ``API_AZURE__STORAGE_ACCOUNT``). ``make infra-outputs``
            prints them.
    """

    model_config = SettingsConfigDict(
        env_file=ENV_FILE,
        env_prefix="API_",
        env_nested_delimiter="__",
        extra="ignore",
    )

    DEBUG: bool = False
    CORS_ORIGINS: list[str] = []
    HOST: str = "127.0.0.1"
    PORT: int = 8000
    LOG_LEVEL: LogLevel | None = "INFO"
    DATABASE_URL: str
    DATABASE_ENTRA_AUTH: bool = False
    JWT_SECRET: SecretStr
    JWT_TTL_MINUTES: int = 60
    SANDBOX_AUTH_SECRET: SecretStr
    AZURE: AzureConfig

    @field_validator("LOG_LEVEL", mode="before")
    @classmethod
    def _parse_log_level(cls, value: Any) -> Any:
        if isinstance(value, str):
            value = value.strip().upper()
            if value in _LOGGING_DISABLED:
                return None
        return value


@lru_cache
def get_settings() -> Settings:
    """Return the process-wide settings, loading them on first call.

    Works as a FastAPI dependency (``Depends(get_settings)``), so tests can swap it
    out through ``app.dependency_overrides``.

    Returns:
        The cached ``Settings`` instance.
    """
    return Settings()  # pyright: ignore[reportCallIssue]

from functools import lru_cache
from pathlib import Path
from typing import Any, Self

from pydantic import Field, HttpUrl, SecretStr, field_validator, model_validator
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
        DATABASE_POOL_SIZE: Database connections this process keeps open. At least
            ``LAUNCH_CONCURRENCY``, so launches can't take every connection.
        DATABASE_MAX_OVERFLOW: Extra connections opened under load, beyond
            ``DATABASE_POOL_SIZE``, and closed again when returned.
        DATABASE_POOL_TIMEOUT_S: How long a request waits for a free connection
            before failing, in seconds.
        DATABASE_PGBOUNCER: The URL points at PgBouncer in transaction mode (Azure's
            built-in one, port 6432): turns off asyncpg's prepared statement cache,
            whose statements wouldn't survive a change of server connection.
        JWT_SECRET: Key that signs and verifies access tokens (HS256).
        JWT_TTL_MINUTES: How long an access token stays valid.
        SANDBOX_AUTH_SECRET: Value the ``/internal`` routes require in the
            ``X-Sandbox-Auth`` header. In Azure the sandbox egress proxy adds it
            from the sandbox group secret ``sandbox-auth``, which must hold the same
            value.
        REDIS_URL: Redis for live turn events: ``redis://localhost:6379`` locally,
            ``rediss://<host>:10000`` in Azure (``make infra-outputs`` prints it).
        REDIS_ENTRA_AUTH: Sign in to Redis with Microsoft Entra tokens (Azure
            Managed Redis, which has access keys off). Off for local Redis.
        INTERNAL_BASE_URL: The API's public URL, which turn sandboxes call the
            ``/internal`` routes on (sandboxes can't reach internal-only ingress).
            Its host is the only API host the sandbox egress policy allows. None:
            turns can't be launched, and every message fails.
        TURN_TIMEOUT_S: Wall-clock limit of a turn, in seconds. Keep it well below
            the sandbox group's ``defaultTimeoutSeconds`` (3600).
        TURN_MAX_TURNS: Most agent loop iterations in one turn.
        LAUNCH_CONCURRENCY: Most turn launches one API process's recovery loop
            runs at once.
        TURN_RECOVERY: Run the recovery loop in this process: it launches turns,
            ends those whose runner can't (lost, past their deadline, stopped) and
            deletes every finished turn's sandbox. Every replica runs it; turn it
            off only for an extra local instance or tests. A process without it
            launches nothing.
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
    DATABASE_POOL_SIZE: int = Field(default=20, gt=0)
    DATABASE_MAX_OVERFLOW: int = Field(default=10, ge=0)
    DATABASE_POOL_TIMEOUT_S: float = Field(default=10, gt=0)
    DATABASE_PGBOUNCER: bool = False
    JWT_SECRET: SecretStr
    JWT_TTL_MINUTES: int = 60
    SANDBOX_AUTH_SECRET: SecretStr
    REDIS_URL: str = "redis://localhost:6379"
    REDIS_ENTRA_AUTH: bool = False
    INTERNAL_BASE_URL: HttpUrl | None = None
    TURN_TIMEOUT_S: int = Field(default=1800, gt=0)
    TURN_MAX_TURNS: int = Field(default=100, gt=0)
    LAUNCH_CONCURRENCY: int = Field(default=20, gt=0)
    TURN_RECOVERY: bool = True
    AZURE: AzureConfig

    @field_validator("LOG_LEVEL", mode="before")
    @classmethod
    def _parse_log_level(cls, value: Any) -> Any:
        if isinstance(value, str):
            value = value.strip().upper()
            if value in _LOGGING_DISABLED:
                return None
        return value

    @model_validator(mode="after")
    def _launches_fit_the_pool(self) -> Self:
        # A launch holds a connection while it prepares the workspace; requests
        # from running turns must still find one.
        if self.LAUNCH_CONCURRENCY > self.DATABASE_POOL_SIZE:
            raise ValueError(
                "LAUNCH_CONCURRENCY must not exceed DATABASE_POOL_SIZE "
                f"({self.LAUNCH_CONCURRENCY} > {self.DATABASE_POOL_SIZE})"
            )
        return self


@lru_cache
def get_settings() -> Settings:
    """Return the process-wide settings, loading them on first call.

    Works as a FastAPI dependency (``Depends(get_settings)``), so tests can swap it
    out through ``app.dependency_overrides``.

    Returns:
        The cached ``Settings`` instance.
    """
    return Settings()  # pyright: ignore[reportCallIssue]

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """API configuration, read from ``API_``-prefixed env vars and ``.env``.

    Attributes:
        debug: Serve the OpenAPI docs and auto-reload the server on code changes.
        cors_origins: Origins allowed to make cross-origin requests. In env vars and
            ``.env``, give a JSON list, e.g. ``["http://localhost:3000"]``.
        host: Interface the server binds to.
        port: Port the server listens on.
    """

    model_config = SettingsConfigDict(
        env_file=".env", env_prefix="API_", extra="ignore"
    )

    debug: bool = False
    cors_origins: list[str] = []
    host: str = "127.0.0.1"
    port: int = 8000


@lru_cache
def get_settings() -> Settings:
    """Return the process-wide settings, loading them on first call.

    Works as a FastAPI dependency (``Depends(get_settings)``), so tests can swap it
    out through ``app.dependency_overrides``.

    Returns:
        The cached ``Settings`` instance.
    """
    return Settings()

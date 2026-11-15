import asyncio
import uuid
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager, suppress
from typing import Any

import uvicorn
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from core.conversations import TurnLaunchConfig, run_recovery
from core.infra.azure import open_azure_infra
from core.infra.database import DatabaseSessionManager
from core.infra.redis import open_redis
from core.logs import configure_logging

from .routers import auth, conversations, internal, misc, turns, users, workspaces
from .settings import Settings, get_settings


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the FastAPI application.

    Args:
        settings: Configuration to build the app with. If None, use
            ``get_settings()``.

    Returns:
        The configured app with CORS set up and every router included. A database
        session manager for ``settings.DATABASE_URL`` lives on ``app.state.db``, and
        the Azure clients for ``settings.AZURE`` on ``app.state.azure``, the Redis
        client on ``app.state.redis`` and how turns are run on
        ``app.state.launch_config``, while the app runs; the turn recovery loop,
        which also launches turns, runs meanwhile when ``settings.TURN_RECOVERY``
        is on. Logging is
        configured from ``settings.LOG_LEVEL``. The OpenAPI schema and docs are
        served only when ``settings.DEBUG`` is true.
    """
    settings = settings or get_settings()
    # Here rather than in main(): with reload on, uvicorn serves the app from a
    # child process that only imports this module.
    configure_logging(settings.LOG_LEVEL)
    debug = settings.DEBUG

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
        async with (
            DatabaseSessionManager.from_url(
                settings.DATABASE_URL,
                entra_auth=settings.DATABASE_ENTRA_AUTH,
                **_engine_options(settings),
            ) as db,
            open_azure_infra(settings.AZURE) as azure,
            open_redis(
                settings.REDIS_URL, entra_auth=settings.REDIS_ENTRA_AUTH
            ) as redis,
        ):
            app.state.db = db
            app.state.azure = azure
            app.state.redis = redis
            app.state.launch_config = launch_config = _launch_config(settings)
            recovery = (
                asyncio.create_task(
                    run_recovery(
                        db,
                        azure,
                        redis,
                        launch=launch_config,
                        launch_concurrency=settings.LAUNCH_CONCURRENCY,
                    ),
                    name="turn-recovery",
                )
                if settings.TURN_RECOVERY
                else None
            )
            try:
                yield
            finally:
                if recovery is not None:
                    recovery.cancel()
                    with suppress(asyncio.CancelledError):
                        await recovery

    app = FastAPI(
        title="API",
        description=(
            "Endpoints that require authentication take an access token from "
            "**Sign up** or **Sign in**, sent as `Authorization: Bearer "
            "<access_token>`. Errors have a JSON body with a `detail` field."
        ),
        openapi_tags=[
            {"name": "misc", "description": "Service status."},
            {"name": "auth", "description": "Create accounts and get access tokens."},
            {"name": "users", "description": "User accounts."},
            {"name": "workspaces", "description": "Workspaces and their files."},
            {
                "name": "conversations",
                "description": "Chats with the agent and their history.",
            },
            {"name": "turns", "description": "Messages the agent works on."},
        ],
        debug=debug,
        lifespan=lifespan,
        docs_url="/docs" if debug else None,
        redoc_url="/redoc" if debug else None,
        openapi_url="/openapi.json" if debug else None,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.CORS_ORIGINS,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(misc.router)
    app.include_router(auth.router)
    app.include_router(users.router)
    app.include_router(workspaces.router)
    app.include_router(conversations.router)
    app.include_router(turns.router)
    app.include_router(internal.router)
    return app


def _engine_options(settings: Settings) -> dict[str, Any]:
    options: dict[str, Any] = {
        "pool_size": settings.DATABASE_POOL_SIZE,
        "max_overflow": settings.DATABASE_MAX_OVERFLOW,
        "pool_timeout": settings.DATABASE_POOL_TIMEOUT_S,
        "pool_pre_ping": True,
        # Below the server's idle limits, so a pooled connection is never stale.
        "pool_recycle": 1800,
    }
    if settings.DATABASE_PGBOUNCER:
        # In transaction mode consecutive statements may run on different server
        # connections, so nothing prepared may be reused: no caches, and unique
        # names so two clients' statements never collide on one server connection.
        options["connect_args"] = {
            "prepared_statement_cache_size": 0,  # SQLAlchemy's cache
            "statement_cache_size": 0,  # asyncpg's own
            "prepared_statement_name_func": lambda: f"__asyncpg_{uuid.uuid4()}__",
        }
    return options


def _launch_config(settings: Settings) -> TurnLaunchConfig | None:
    if settings.INTERNAL_BASE_URL is None:
        return None
    return TurnLaunchConfig(
        api_base_url=str(settings.INTERNAL_BASE_URL).rstrip("/"),
        max_turns=settings.TURN_MAX_TURNS,
        timeout_s=settings.TURN_TIMEOUT_S,
        sandbox_lifetime_s=settings.SANDBOX_LIFETIME_S,
    )


app = create_app()


def main() -> None:
    settings = get_settings()
    uvicorn.run(
        "api.main:app", host=settings.HOST, port=settings.PORT, reload=settings.DEBUG
    )

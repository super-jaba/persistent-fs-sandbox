import uvicorn
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .routers import misc
from .settings import Settings, get_settings


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the FastAPI application.

    Args:
        settings: Configuration to build the app with. If None, use
            ``get_settings()``.

    Returns:
        The configured app with CORS set up and every router included. The OpenAPI
        schema and docs are served only when ``settings.debug`` is true.
    """
    settings = settings or get_settings()
    debug = settings.debug

    app = FastAPI(
        title="API",
        debug=debug,
        docs_url="/docs" if debug else None,
        redoc_url="/redoc" if debug else None,
        openapi_url="/openapi.json" if debug else None,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(misc.router)
    return app


app = create_app()


def main() -> None:
    settings = get_settings()
    uvicorn.run(
        "api.main:app", host=settings.host, port=settings.port, reload=settings.debug
    )

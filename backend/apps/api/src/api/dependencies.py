from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, Request
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from core.conversations import TurnLaunchConfig
from core.infra.azure import AzureInfra
from core.infra.database import DatabaseSessionManager


def get_db(request: Request) -> DatabaseSessionManager:
    """Return the app's database session manager, created in the app lifespan.

    Args:
        request: Incoming request, used to reach ``app.state``.

    Returns:
        The process-wide ``DatabaseSessionManager``.
    """
    return request.app.state.db


async def get_session(
    db: Annotated[DatabaseSessionManager, Depends(get_db)],
) -> AsyncIterator[AsyncSession]:
    """Provide a session for the duration of a request.

    Uncommitted changes are rolled back when the request finishes.

    Args:
        db: Session manager to open the session on.

    Yields:
        A fresh ``AsyncSession``.
    """
    async with db.session() as session:
        yield session


DbDep = Annotated[DatabaseSessionManager, Depends(get_db)]
SessionDep = Annotated[AsyncSession, Depends(get_session)]
# Closed when the route function returns, before the response body is sent: for
# streaming responses that must not hold a database connection while they stream.
ShortSessionDep = Annotated[AsyncSession, Depends(get_session, scope="function")]


def get_azure(request: Request) -> AzureInfra:
    """Return the app's Azure clients, opened in the app lifespan.

    Args:
        request: Incoming request, used to reach ``app.state``.

    Returns:
        The process-wide ``AzureInfra``.
    """
    return request.app.state.azure


AzureDep = Annotated[AzureInfra, Depends(get_azure)]


def get_launch_config(request: Request) -> TurnLaunchConfig | None:
    """Return how the app runs turns, set in the app lifespan.

    Args:
        request: Incoming request, used to reach ``app.state``.

    Returns:
        The launch config, or None when the API has no ``INTERNAL_BASE_URL``.
    """
    return request.app.state.launch_config


LaunchConfigDep = Annotated[TurnLaunchConfig | None, Depends(get_launch_config)]


def get_redis(request: Request) -> Redis:
    """Return the app's Redis client, opened in the app lifespan.

    Args:
        request: Incoming request, used to reach ``app.state``.

    Returns:
        The process-wide Redis client.
    """
    return request.app.state.redis


RedisDep = Annotated[Redis, Depends(get_redis)]

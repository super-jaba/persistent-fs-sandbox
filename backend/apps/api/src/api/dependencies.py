from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from core.infra.azure import AzureInfra
from core.infra.database import DatabaseSessionManager

from .launcher import TurnLauncher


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


SessionDep = Annotated[AsyncSession, Depends(get_session)]


def get_azure(request: Request) -> AzureInfra:
    """Return the app's Azure clients, opened in the app lifespan.

    Args:
        request: Incoming request, used to reach ``app.state``.

    Returns:
        The process-wide ``AzureInfra``.
    """
    return request.app.state.azure


AzureDep = Annotated[AzureInfra, Depends(get_azure)]


def get_launcher(request: Request) -> TurnLauncher:
    """Return the app's turn launcher, created in the app lifespan.

    Args:
        request: Incoming request, used to reach ``app.state``.

    Returns:
        The process-wide ``TurnLauncher``.
    """
    return request.app.state.launcher


LauncherDep = Annotated[TurnLauncher, Depends(get_launcher)]

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from types import TracebackType
from typing import Any, Self

from azure.core.credentials_async import AsyncTokenCredential
from azure.identity.aio import DefaultAzureCredential
from sqlalchemy import URL
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from .entra import use_entra_auth


class DatabaseSessionManager:
    """Own an async engine and hand out sessions that roll back on exit.

    Sessions never commit implicitly: call ``await session.commit()`` to persist
    changes. Whatever is left uncommitted when the ``async with`` block exits,
    normally or through an exception, is rolled back.

    Example::

        async with DatabaseSessionManager.from_url(
            "postgresql+asyncpg://user:pass@localhost/app", pool_pre_ping=True
        ) as db:
            async with db.session() as session:
                session.add(Document(title="Hello"))
                await session.commit()
    """

    def __init__(
        self, engine: AsyncEngine, *, credential: AsyncTokenCredential | None = None
    ) -> None:
        """Wrap an existing engine.

        Args:
            engine: Async engine to open sessions on. The manager disposes it in
                ``dispose``.
            credential: Credential the engine signs in with, if any. The manager
                closes it in ``dispose``, after the engine.
        """
        self._engine = engine
        self._credential = credential
        self._sessionmaker = async_sessionmaker(engine, expire_on_commit=False)

    @classmethod
    def from_url(
        cls, url: str | URL, *, entra_auth: bool = False, **engine_kwargs: Any
    ) -> Self:
        """Create a manager with a new engine.

        Args:
            url: Database URL with an async driver, e.g. ``postgresql+asyncpg://...``.
            entra_auth: Sign in with Microsoft Entra tokens from a
                ``DefaultAzureCredential`` instead of the URL's password (Azure
                Database for PostgreSQL). The URL's user is the Entra principal's
                name on the server. In Azure, set ``AZURE_CLIENT_ID`` to pick the
                managed identity; locally it resolves to ``az login``.
            **engine_kwargs: Passed through to ``create_async_engine``, e.g.
                ``pool_pre_ping=True`` or ``echo=True``.

        Returns:
            A manager owning the newly created engine, and the credential when
            ``entra_auth`` is set.
        """
        engine = create_async_engine(url, **engine_kwargs)
        if not entra_auth:
            return cls(engine)
        credential = DefaultAzureCredential()
        use_entra_auth(engine, credential)
        return cls(engine, credential=credential)

    @property
    def engine(self) -> AsyncEngine:
        """The underlying async engine."""
        return self._engine

    @asynccontextmanager
    async def session(self) -> AsyncGenerator[AsyncSession]:
        """Open a session that is rolled back when the block exits.

        Returns:
            The ``async with`` block receives a fresh ``AsyncSession``. Changes not
            committed with ``await session.commit()`` are discarded on exit.
        """
        async with self._sessionmaker() as session:
            try:
                yield session
            finally:
                await session.rollback()

    async def dispose(self) -> None:
        """Close all pooled connections of the engine, then its credential."""
        await self._engine.dispose()
        if self._credential is not None:
            await self._credential.close()

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self.dispose()

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from types import TracebackType
from typing import Any, Self

from sqlalchemy import URL
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)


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

    def __init__(self, engine: AsyncEngine) -> None:
        """Wrap an existing engine.

        Args:
            engine: Async engine to open sessions on. The manager disposes it in
                ``dispose``.
        """
        self._engine = engine
        self._sessionmaker = async_sessionmaker(engine, expire_on_commit=False)

    @classmethod
    def from_url(cls, url: str | URL, **engine_kwargs: Any) -> Self:
        """Create a manager with a new engine.

        Args:
            url: Database URL with an async driver, e.g. ``postgresql+asyncpg://...``.
            **engine_kwargs: Passed through to ``create_async_engine``, e.g.
                ``pool_pre_ping=True`` or ``echo=True``.

        Returns:
            A manager owning the newly created engine.
        """
        return cls(create_async_engine(url, **engine_kwargs))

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
        """Close all pooled connections of the engine."""
        await self._engine.dispose()

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self.dispose()

"""Fixtures for core's tests: a throwaway database and the local Redis.

They need the local Postgres and Redis (``make infra-local-up``), or the URLs in
``CORE_TEST_DATABASE_URL`` and ``CORE_TEST_REDIS_URL``; tests that use them are
skipped when they can't be reached. The database is created for the test session
and dropped at its end; every Redis key a test creates is deleted after it.
"""

import asyncio
import json
import os
import uuid
from collections.abc import Awaitable, Callable, Iterator, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, cast

import pytest
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

from core.infra.azure import AzureInfra
from core.infra.database import DatabaseSessionManager
from core.infra.database.tables import (
    Base,
    Conversation,
    Turn,
    TurnStatus,
    User,
    Workspace,
)
from core.infra.errors import SandboxStartError
from core.infra.sandboxes.models import ExecResult, SandboxRef
from core.streams.launches import LAUNCH_KEY

DATABASE_URL = os.environ.get(
    "CORE_TEST_DATABASE_URL", "postgresql+asyncpg://app:app@localhost:5432/app"
)
REDIS_URL = os.environ.get("CORE_TEST_REDIS_URL", "redis://localhost:6379")


@pytest.fixture(scope="session")
def database_url() -> Iterator[str]:
    """Create a database with every table for the test session, then drop it."""
    admin_url = make_url(DATABASE_URL)
    name = f"core_test_{uuid.uuid4().hex[:12]}"

    async def admin(statement: str) -> None:
        engine = create_async_engine(admin_url, isolation_level="AUTOCOMMIT")
        try:
            async with engine.connect() as connection:
                await connection.execute(text(statement))
        finally:
            await engine.dispose()

    try:
        asyncio.run(admin(f'CREATE DATABASE "{name}"'))
    except Exception as exc:
        pytest.skip(f"No Postgres at {admin_url.render_as_string()}: {exc!r}")
    url = admin_url.set(database=name).render_as_string(hide_password=False)

    async def create_tables() -> None:
        engine = create_async_engine(url)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
        finally:
            await engine.dispose()

    try:
        asyncio.run(create_tables())
        yield url
    finally:
        asyncio.run(admin(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))


@pytest.fixture(scope="session")
def redis_url() -> str:
    """The test Redis, skipping the test when it can't be reached."""

    async def ping() -> None:
        redis = Redis.from_url(REDIS_URL)
        try:
            await redis.ping()
        finally:
            await redis.aclose()

    try:
        asyncio.run(ping())
    except Exception as exc:
        pytest.skip(f"No Redis at {REDIS_URL}: {exc!r}")
    return REDIS_URL


class FakeSandboxes:
    """Stands in for ``AzureSandboxes`` in the recovery loop's and launch's calls.

    Attributes:
        sandboxes: The sandboxes that exist, by id.
        alive: Ids of sandboxes whose runner process is alive.
        failing: Every call raises, like Azure being unreachable.
        deletes: Ids of every sandbox a delete was started for, in order.
        creates: Ids of every sandbox created, in order.
        execs: How many commands were run.
    """

    def __init__(self) -> None:
        self.sandboxes: dict[str, SandboxRef] = {}
        self.alive: set[str] = set()
        self.failing = False
        self.deletes: list[str] = []
        self.creates: list[str] = []
        self.execs = 0

    def add(
        self,
        turn_id: uuid.UUID | None = None,
        *,
        alive: bool = True,
        state: str = "Running",
        labels: Mapping[str, str] | None = None,
        created_at: datetime | None = None,
    ) -> str:
        """Add a sandbox, by default a Running one for a turn, and return its id."""
        sandbox_id = f"sbx-{uuid.uuid4().hex[:8]}"
        all_labels = dict(labels or {})
        if turn_id is not None:
            all_labels["turn"] = turn_id.hex
        self.sandboxes[sandbox_id] = SandboxRef(
            id=sandbox_id,
            state=state,
            labels=all_labels,
            created_at=created_at or datetime.now(UTC),
        )
        if alive:
            self.alive.add(sandbox_id)
        return sandbox_id

    def finish_deletes(self) -> None:
        """Make every sandbox being deleted disappear."""
        for sandbox_id, ref in list(self.sandboxes.items()):
            if ref.state == "Deleting":
                del self.sandboxes[sandbox_id]

    async def list_sandboxes(self, *, labels: Mapping[str, str]) -> list[SandboxRef]:
        self._maybe_fail()
        return [
            ref
            for ref in self.sandboxes.values()
            if all(ref.labels.get(key) == value for key, value in labels.items())
        ]

    async def exec(self, sandbox_id: str, command: str) -> ExecResult:
        self._maybe_fail()
        self.execs += 1
        if "kill -0" not in command:
            # Starting the runner.
            self.alive.add(sandbox_id)
            return ExecResult(exit_code=0, stdout="4242", stderr="")
        alive = sandbox_id in self.alive
        return ExecResult(exit_code=0 if alive else 1, stdout="", stderr="")

    async def create_sandbox(
        self, *, volume_name: str, labels: Mapping[str, str], **_: Any
    ) -> SandboxRef:
        self._maybe_fail()
        sandbox_id = self.add(labels=labels, alive=False)
        self.creates.append(sandbox_id)
        return self.sandboxes[sandbox_id]

    async def begin_create_sandbox(
        self, *, volume_name: str, labels: Mapping[str, str], **_: Any
    ) -> None:
        self._maybe_fail()
        sandbox_id = self.add(labels=labels, alive=False, state="Creating")
        self.creates.append(sandbox_id)

    async def ensure_running(self, sandbox_id: str) -> SandboxRef:
        self._maybe_fail()
        ref = self.sandboxes[sandbox_id]
        if ref.state.lower() in ("failed", "deleting"):
            raise SandboxStartError(f"Sandbox {sandbox_id} is {ref.state}")
        ref = SandboxRef(
            id=ref.id, state="Running", labels=ref.labels, created_at=ref.created_at
        )
        self.sandboxes[sandbox_id] = ref
        return ref

    async def write_file(self, sandbox_id: str, path: str, data: Any, **_: Any) -> None:
        self._maybe_fail()

    async def delete_sandbox(self, sandbox_id: str) -> None:
        self._maybe_fail()
        self.deletes.append(sandbox_id)
        self.sandboxes.pop(sandbox_id, None)
        self.alive.discard(sandbox_id)

    async def begin_delete_sandbox(self, sandbox_id: str) -> None:
        self._maybe_fail()
        self.deletes.append(sandbox_id)
        ref = self.sandboxes.get(sandbox_id)
        if ref is not None:
            self.sandboxes[sandbox_id] = SandboxRef(
                id=ref.id,
                state="Deleting",
                labels=ref.labels,
                created_at=ref.created_at,
            )
            self.alive.discard(sandbox_id)

    def _maybe_fail(self) -> None:
        if self.failing:
            raise RuntimeError("Azure is unreachable")


@dataclass
class World:
    """Everything a test works with: database, Redis and fake Azure.

    Attributes:
        db: Database of the test session, emptied before each test.
        redis: Redis client.
        sandboxes: The fake sandboxes behind ``infra``.
        infra: Azure clients, with only ``sandboxes`` set.
        turn_ids: Turns made with ``make_turn``; their Redis keys are deleted
            after the test.
    """

    db: DatabaseSessionManager
    redis: Redis
    sandboxes: FakeSandboxes = field(default_factory=FakeSandboxes)
    turn_ids: list[uuid.UUID] = field(default_factory=list)

    @property
    def infra(self) -> AzureInfra:
        """Azure clients for the code under test."""
        return cast(AzureInfra, _Infra(self.sandboxes))

    async def make_conversation(self) -> Conversation:
        """Create a conversation, with its own user and workspace."""
        async with self.db.session() as session:
            user = User(username=f"u{uuid.uuid4().hex[:12]}", password_hash="x")
            session.add(user)
            await session.flush()
            workspace = Workspace(owner_id=user.id)
            session.add(workspace)
            await session.flush()
            conversation = Conversation(owner_id=user.id, workspace_id=workspace.id)
            session.add(conversation)
            await session.commit()
            await session.refresh(conversation)
            session.expunge(conversation)
        return conversation

    async def make_turn(
        self,
        status: TurnStatus = TurnStatus.RUNNING,
        *,
        check_in_s: float | None = -1,
        deadline_in_s: float | None = 600,
        conversation_id: uuid.UUID | None = None,
        **values: Any,
    ) -> Turn:
        """Create a turn, in a conversation of its own unless one is given.

        Args:
            status: The turn's status.
            check_in_s: When it is due, from now; None leaves ``check_at`` unset.
            deadline_in_s: When its deadline is, from now; None leaves it unset.
            conversation_id: Conversation to create it in.
            **values: Other column values.

        Returns:
            The turn.
        """
        now = datetime.now(UTC)
        if conversation_id is None:
            conversation_id = (await self.make_conversation()).id
        async with self.db.session() as session:
            turn = Turn(
                conversation_id=conversation_id,
                prompt="Hello",
                status=status,
                check_at=None if check_in_s is None else now + _s(check_in_s),
                deadline_at=None if deadline_in_s is None else now + _s(deadline_in_s),
                **values,
            )
            session.add(turn)
            await session.commit()
            await session.refresh(turn)
            # Closing the session rolls back, which would expire it.
            session.expunge(turn)
        self.turn_ids.append(turn.id)
        return turn

    async def get_turn(self, turn_id: uuid.UUID) -> Turn:
        """Read a turn as it is now."""
        async with self.db.session() as session:
            turn = await session.get(Turn, turn_id)
            assert turn is not None
            session.expunge(turn)
            return turn

    async def check_in_s(self, turn_id: uuid.UUID) -> float | None:
        """Seconds until the turn is due, by Postgres's clock; None if unset."""
        async with self.db.session() as session:
            value = await session.scalar(
                text(
                    "SELECT extract(epoch FROM check_at - now()) FROM turns"
                    " WHERE id = :id"
                ),
                {"id": turn_id},
            )
        return None if value is None else float(value)

    async def set_heartbeat(self, turn_id: uuid.UUID, *, age_s: float) -> None:
        """Store a heartbeat ``age_s`` seconds old, by Redis's clock."""
        seconds, micros = await self.redis.time()
        await self.redis.set(
            f"turn:{turn_id}:hb", str(seconds + micros / 1_000_000 - age_s)
        )

    async def stream_statuses(self, turn_id: uuid.UUID) -> list[str]:
        """The ``turn_status`` events in a turn's live stream, in order."""
        entries: Any = await self.redis.xrange(f"turn:{turn_id}:events")
        statuses = []
        for _, fields in entries:
            for event in json.loads(fields["events"]):
                if event["type"] == "turn_status":
                    statuses.append(event["status"])
        return statuses


class _Infra:
    def __init__(self, sandboxes: FakeSandboxes) -> None:
        self.sandboxes = sandboxes


def _s(seconds: float) -> timedelta:
    return timedelta(seconds=seconds)


@pytest.fixture
def run(
    database_url: str, redis_url: str
) -> Callable[[Callable[[World], Awaitable[None]]], None]:
    """Run an async test body against an emptied database and Redis.

    The launch doorbell is emptied before and after it.
    """

    def runner(body: Callable[[World], Awaitable[None]]) -> None:
        async def main() -> None:
            async with DatabaseSessionManager.from_url(database_url) as db:
                async with db.session() as session:
                    await session.execute(text("TRUNCATE users CASCADE"))
                    await session.commit()
                redis = Redis.from_url(redis_url, decode_responses=True)
                await redis.delete(LAUNCH_KEY)
                world = World(db=db, redis=redis)
                try:
                    await body(world)
                finally:
                    await redis.delete(LAUNCH_KEY)
                    for turn_id in world.turn_ids:
                        await redis.delete(
                            *(
                                f"turn:{turn_id}:{part}"
                                for part in ("hb", "events", "auth")
                            )
                        )
                    await redis.aclose()

        asyncio.run(main())

    return runner

import asyncio
import logging
import uuid
from collections.abc import Coroutine
from typing import Any

from redis.asyncio import Redis

from core.conversations import (
    TurnLaunchConfig,
    announce_turn_end,
    fail_turn,
    launch_turn,
    release_turn_sandbox,
)
from core.infra.azure import AzureInfra
from core.infra.database import DatabaseSessionManager
from core.infra.database.tables import TurnStatus, TurnStopReason

logger = logging.getLogger(__name__)

# How long shutdown waits for launches and releases in flight. ACA gives a
# replica 30 s between SIGTERM and SIGKILL.
SHUTDOWN_WAIT_S = 25.0


class TurnLauncher:
    """Starts turns in their sandboxes and deletes the sandboxes afterwards.

    Both run as background tasks of this API process, so a request never waits
    for a sandbox. At most ``concurrency`` launches run at once; the rest queue.
    Shutdown waits up to ``SHUTDOWN_WAIT_S`` for tasks in flight.

    Example::

        launcher = TurnLauncher(db, azure, redis, config, concurrency=20)
        launcher.launch(turn.id)  # after start_turn commits
        launcher.release(turn.id, turn.sandbox_id)  # after complete_turn
        await launcher.aclose()  # at shutdown
    """

    def __init__(
        self,
        db: DatabaseSessionManager,
        azure: AzureInfra,
        redis: Redis,
        config: TurnLaunchConfig | None,
        *,
        concurrency: int,
    ) -> None:
        """Create a launcher with no tasks yet.

        Args:
            db: Database to open sessions on.
            azure: Azure clients.
            redis: Redis client for the turns' live events.
            config: How turns are run. None when the API has no
                ``INTERNAL_BASE_URL``: every turn then fails at launch.
            concurrency: Most launches in flight at once.
        """
        self._db = db
        self._azure = azure
        self._redis = redis
        self._config = config
        self._slots = asyncio.Semaphore(concurrency)
        self._tasks: set[asyncio.Task[None]] = set()

    def launch(self, turn_id: uuid.UUID) -> None:
        """Start launching a ``starting`` turn in the background.

        Args:
            turn_id: Id of the turn; ``start_turn`` must have committed it.
        """
        self._spawn(self._launch(turn_id), f"launch-{turn_id}")

    def release(self, turn_id: uuid.UUID, sandbox_id: str | None) -> None:
        """Start deleting a finished turn's sandbox in the background.

        Args:
            turn_id: Id of the turn.
            sandbox_id: Its sandbox, if known (``Turn.sandbox_id``).
        """
        self._spawn(
            release_turn_sandbox(self._azure, turn_id=turn_id, sandbox_id=sandbox_id),
            f"release-{turn_id}",
        )

    async def aclose(self) -> None:
        """Wait for the tasks in flight, then cancel any that are still running."""
        if not self._tasks:
            return
        _, pending = await asyncio.wait(self._tasks, timeout=SHUTDOWN_WAIT_S)
        for task in pending:
            logger.warning("Cancelling %s at shutdown", task.get_name())
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)

    async def _launch(self, turn_id: uuid.UUID) -> None:
        async with self._slots:
            if self._config is None:
                logger.error(
                    "Can't launch turn %s: API_INTERNAL_BASE_URL is not set", turn_id
                )
                async with self._db.session() as session:
                    failed = await fail_turn(
                        session, turn_id=turn_id, stop_reason=TurnStopReason.ERROR
                    )
                if failed:
                    await announce_turn_end(self._redis, turn_id, TurnStatus.FAILED)
                return
            await launch_turn(
                self._db,
                self._azure,
                self._redis,
                turn_id=turn_id,
                config=self._config,
            )

    def _spawn(self, work: Coroutine[Any, Any, None], name: str) -> None:
        task = asyncio.create_task(_logged(work, name), name=name)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)


async def _logged(work: Coroutine[Any, Any, None], name: str) -> None:
    try:
        await work
    except Exception:
        logger.exception("Background task %s failed", name)

import hmac
import logging
import uuid

from redis.asyncio import Redis

from core.infra.database import DatabaseSessionManager
from core.infra.database.tables import Turn, TurnStatus
from core.streams import (
    cache_turn_auth,
    cached_turn_auth,
    forget_turn_auth,
    heartbeat_age,
    publish_status,
)

from .actions import check_turn_token
from .errors import InvalidTurnTokenError
from .tokens import hash_turn_token

logger = logging.getLogger(__name__)

# A runner silent this long (it heartbeats every 15 s) shows as unresponsive.
UNRESPONSIVE_S = 45


async def announce_turn_running(redis: Redis, turn: Turn) -> None:
    """Open a turn's live stream once it runs: cache its token, publish ``running``.

    Never raises: the stream is best-effort, so a Redis error is logged (the events
    route then checks the token in the database instead).

    Args:
        redis: Redis client.
        turn: The turn, as ``set_turn_running`` returned it.
    """
    try:
        if turn.token_hash is not None:
            await cache_turn_auth(redis, turn.id, turn.token_hash)
        await publish_status(redis, turn.id, "running")
    except Exception:
        logger.exception("Couldn't publish the start of turn %s", turn.id)


async def announce_turn_end(
    redis: Redis, turn_id: uuid.UUID, status: TurnStatus
) -> None:
    """End a finished turn's live stream with its status; drop its cached token.

    Never raises: the stream is best-effort, so a Redis error is logged.

    Args:
        redis: Redis client.
        turn_id: Id of the turn.
        status: ``completed`` or ``failed``.
    """
    try:
        await publish_status(
            redis, turn_id, "completed" if status == TurnStatus.COMPLETED else "failed"
        )
        await forget_turn_auth(redis, turn_id)
    except Exception:
        logger.exception("Couldn't publish the end of turn %s", turn_id)


async def announce_turn_stopping(redis: Redis, turn_id: uuid.UUID) -> None:
    """Publish that a turn is stopping, and drop its cached token.

    Dropping the token is what shuts the runner out of the live events and
    heartbeat routes: they then check the database, find the turn no longer
    running, and answer 409. Never raises: a Redis error is logged, and the
    recovery loop drops the token again when it handles the stopping turn.

    Args:
        redis: Redis client.
        turn_id: Id of the turn, as ``stop_turn`` or ``complete_turn`` left it.
    """
    try:
        await forget_turn_auth(redis, turn_id)
        await publish_status(redis, turn_id, "stopping")
    except Exception:
        logger.exception("Couldn't publish that turn %s is stopping", turn_id)


async def announce_turn_stopped(redis: Redis, turn: Turn) -> None:
    """Announce what ``stop_turn`` did: the end of a turn it failed outright (one
    that was still ``starting``), or that a running one is stopping.

    Never raises, like the announcements it makes.

    Args:
        redis: Redis client.
        turn: The turn, as ``stop_turn`` returned it.
    """
    if turn.status == TurnStatus.FAILED:
        await announce_turn_end(redis, turn.id, turn.status)
    else:
        await announce_turn_stopping(redis, turn.id)


async def runner_responsive(redis: Redis, turn_id: uuid.UUID) -> bool:
    """Tell whether a turn's runner has been heard from lately, for the UI.

    Only a hint: the recovery loop decides whether a runner is lost. Never raises.

    Args:
        redis: Redis client.
        turn_id: Id of the turn.

    Returns:
        False if its last heartbeat is older than ``UNRESPONSIVE_S``; True
        otherwise, including when there is none or Redis can't be read.
    """
    try:
        age = await heartbeat_age(redis, turn_id)
    except Exception:
        logger.warning("Couldn't read the heartbeat of turn %s", turn_id, exc_info=True)
        return True
    return age is None or age <= UNRESPONSIVE_S


async def authorize_turn_events(
    redis: Redis, db: DatabaseSessionManager, *, turn_id: uuid.UUID, token: str
) -> None:
    """Check that a runner's token belongs to a running turn, for live events.

    Reads the hash cached at launch. Only when there is none (evicted, or the turn
    has finished) does it read the turn from the database, re-caching the hash if
    the turn still runs. Never writes to the database.

    Args:
        redis: Redis client.
        db: Database for the fallback read.
        turn_id: Id of the turn.
        token: The runner's turn token.

    Raises:
        InvalidTurnTokenError: If the token isn't the turn's.
        TurnNotActiveError: If the turn isn't ``running``.
    """
    cached = await cached_turn_auth(redis, turn_id)
    if cached is not None:
        if not hmac.compare_digest(cached, hash_turn_token(token)):
            raise InvalidTurnTokenError(f"Not allowed to write to turn {turn_id}.")
        return
    async with db.session() as session:
        turn = await check_turn_token(session, turn_id=turn_id, token=token)
        # Read before the session closes: its rollback expires the object.
        token_hash = turn.token_hash
    if token_hash is not None:
        await cache_turn_auth(redis, turn_id, token_hash)

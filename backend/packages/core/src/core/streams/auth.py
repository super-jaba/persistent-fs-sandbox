import uuid
from typing import cast

from redis.asyncio import Redis

from .events import ACTIVE_TTL_S


def auth_key(turn_id: uuid.UUID) -> str:
    """Return the Redis key caching a running turn's token hash.

    Args:
        turn_id: Id of the turn.

    Returns:
        The key.
    """
    return f"turn:{turn_id}:auth"


async def cache_turn_auth(redis: Redis, turn_id: uuid.UUID, token_hash: str) -> None:
    """Cache a running turn's token hash, so live events skip the database.

    Args:
        redis: Redis client.
        turn_id: Id of the turn.
        token_hash: The hash stored on the turn (``Turn.token_hash``).
    """
    await redis.set(auth_key(turn_id), token_hash, ex=ACTIVE_TTL_S)


async def cached_turn_auth(redis: Redis, turn_id: uuid.UUID) -> str | None:
    """Return a turn's cached token hash.

    Args:
        redis: Redis client.
        turn_id: Id of the turn.

    Returns:
        The hash, or None if none is cached (never cached, evicted, or the turn
        has finished).
    """
    # decode_responses: a str, or None.
    return cast(str | None, await redis.get(auth_key(turn_id)))


async def forget_turn_auth(redis: Redis, turn_id: uuid.UUID) -> None:
    """Drop a turn's cached token hash, once the turn has finished.

    Args:
        redis: Redis client.
        turn_id: Id of the turn.
    """
    await redis.delete(auth_key(turn_id))

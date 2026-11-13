import uuid
from typing import Any

from redis.asyncio import Redis

# Longer than any turn can last, so a stale heartbeat stays visible to the
# recovery loop rather than looking like one that was never sent.
HEARTBEAT_TTL_S = 3600

# Stores the Redis server's own time, so every reader compares it with the same
# clock.
_RECORD = """
local now = redis.call('TIME')
local at = string.format('%d.%06d', tonumber(now[1]), tonumber(now[2]))
redis.call('SET', KEYS[1], at, 'EX', ARGV[1])
"""


def heartbeat_key(turn_id: uuid.UUID) -> str:
    """Return the Redis key holding when a turn's runner last sent a heartbeat.

    Args:
        turn_id: Id of the turn.

    Returns:
        The key.
    """
    return f"turn:{turn_id}:hb"


async def record_heartbeat(redis: Redis, turn_id: uuid.UUID) -> None:
    """Record that a turn's runner is alive, at the Redis server's current time.

    Args:
        redis: Redis client.
        turn_id: Id of the turn.
    """
    await redis.eval(_RECORD, 1, heartbeat_key(turn_id), HEARTBEAT_TTL_S)


async def heartbeat_age(redis: Redis, turn_id: uuid.UUID) -> float | None:
    """Return how long ago a turn's runner last sent a heartbeat.

    Both times are the Redis server's, read in one round trip.

    Args:
        redis: Redis client.
        turn_id: Id of the turn.

    Returns:
        The age in seconds, or None if there is no heartbeat: none was sent yet,
        it expired, or Redis lost it. None is never evidence that the runner is
        dead.
    """
    async with redis.pipeline(transaction=False) as pipe:
        pipe.get(heartbeat_key(turn_id))
        pipe.time()
        # decode_responses: the value is a str; TIME is (seconds, microseconds).
        results: list[Any] = await pipe.execute()
    beat, (seconds, micros) = results
    if beat is None:
        return None
    return max(0.0, seconds + micros / 1_000_000 - float(beat))

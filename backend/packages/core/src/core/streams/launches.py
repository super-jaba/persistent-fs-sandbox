import asyncio
import logging
import uuid

from redis.asyncio import Redis

logger = logging.getLogger(__name__)

# The launch doorbell: a list the API pushes new turns' ids to, and the recovery
# loops block on.
LAUNCH_KEY = "turns:launch"
# Rings nobody reads expire, and the key stays evictable (VolatileLRU).
DOORBELL_TTL_S = 60


async def ring_launch(redis: Redis, turn_id: uuid.UUID) -> None:
    """Wake a recovery loop to launch a turn that was just started.

    Only a hint: a loop launches the turn on its next poll anyway, so a ring that
    is lost costs a few seconds. Never raises.

    Args:
        redis: Redis client.
        turn_id: Id of the turn; ``start_turn`` must have committed it.
    """
    try:
        async with redis.pipeline(transaction=True) as pipe:
            pipe.lpush(LAUNCH_KEY, str(turn_id))
            pipe.expire(LAUNCH_KEY, DOORBELL_TTL_S)
            await pipe.execute()
    except Exception:
        logger.warning("Couldn't ring the launch of turn %s", turn_id, exc_info=True)


async def wait_for_launch(redis: Redis, timeout_s: float) -> None:
    """Wait until a launch is rung, or ``timeout_s`` has passed.

    Takes one ring, so each ring wakes one waiter. If Redis fails, just waits out
    the timeout. Never raises.

    Args:
        redis: Redis client.
        timeout_s: Longest wait, in seconds. Keep it below the client's socket
            timeout.
    """
    try:
        await redis.brpop([LAUNCH_KEY], timeout=timeout_s)
    except Exception:
        logger.warning("Couldn't wait for a launch ring", exc_info=True)
        await asyncio.sleep(timeout_s)

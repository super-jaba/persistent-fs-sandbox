import asyncio
import uuid

import pytest
from redis.asyncio import Redis

from core.streams import ring_launch, wait_for_launch
from core.streams.launches import DOORBELL_TTL_S, LAUNCH_KEY


def test_a_ring_wakes_a_waiter_at_once(run):
    async def body(world):
        loop = asyncio.get_running_loop()
        started = loop.time()
        waiter = asyncio.create_task(wait_for_launch(world.redis, 5))
        await asyncio.sleep(0.1)

        await ring_launch(world.redis, uuid.uuid4())
        await waiter

        assert loop.time() - started < 1
        assert await world.redis.llen(LAUNCH_KEY) == 0

    run(body)


def test_waiting_with_no_ring_ends_at_the_timeout(run):
    async def body(world):
        loop = asyncio.get_running_loop()
        started = loop.time()

        await wait_for_launch(world.redis, 0.2)

        assert loop.time() - started == pytest.approx(0.2, abs=0.15)

    run(body)


def test_unread_rings_expire(run):
    async def body(world):
        await ring_launch(world.redis, uuid.uuid4())

        assert 0 < await world.redis.ttl(LAUNCH_KEY) <= DOORBELL_TTL_S

    run(body)


def test_ringing_never_raises_when_redis_fails(run):
    async def body(world):
        broken = Redis.from_url("redis://localhost:1", socket_timeout=0.2)
        try:
            await ring_launch(broken, uuid.uuid4())
        finally:
            await broken.aclose()

    run(body)

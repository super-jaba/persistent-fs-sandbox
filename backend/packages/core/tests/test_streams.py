import asyncio
import uuid

import pytest

from agent_protocol import TextDelta
from core.conversations import runner_responsive
from core.streams import heartbeat_age, publish_events, publish_status, record_heartbeat


def test_heartbeat_age_by_redis_time(run):
    async def body(world):
        turn_id = uuid.uuid4()
        world.turn_ids.append(turn_id)

        missing = await heartbeat_age(world.redis, turn_id)
        await record_heartbeat(world.redis, turn_id)
        await asyncio.sleep(0.2)
        age = await heartbeat_age(world.redis, turn_id)

        assert missing is None
        assert age == pytest.approx(0.2, abs=0.15)
        assert await world.redis.ttl(f"turn:{turn_id}:hb") > 3500

    run(body)


def test_runner_responsive_unless_its_heartbeat_is_stale(run):
    async def body(world):
        turn_id = uuid.uuid4()
        world.turn_ids.append(turn_id)

        none = await runner_responsive(world.redis, turn_id)
        await world.set_heartbeat(turn_id, age_s=10)
        fresh = await runner_responsive(world.redis, turn_id)
        await world.set_heartbeat(turn_id, age_s=50)
        stale = await runner_responsive(world.redis, turn_id)

        assert (none, fresh, stale) == (True, True, False)

    run(body)


def test_stopping_drops_runner_batches_still_in_flight(run):
    async def body(world):
        turn_id = uuid.uuid4()
        world.turn_ids.append(turn_id)
        await publish_status(world.redis, turn_id, "running")
        added = await publish_events(world.redis, turn_id, [TextDelta(seq=0, text="a")])

        await publish_status(world.redis, turn_id, "stopping")
        late = await publish_events(world.redis, turn_id, [TextDelta(seq=1, text="b")])

        assert (added, late) == (1, 0)
        assert await world.stream_statuses(turn_id) == ["running", "stopping"]

    run(body)


def test_ending_a_stream_twice_adds_one_end(run):
    async def body(world):
        turn_id = uuid.uuid4()
        world.turn_ids.append(turn_id)
        await publish_status(world.redis, turn_id, "stopping")

        await publish_status(world.redis, turn_id, "failed")
        await publish_status(world.redis, turn_id, "failed")

        assert await world.stream_statuses(turn_id) == ["stopping", "failed"]

    run(body)

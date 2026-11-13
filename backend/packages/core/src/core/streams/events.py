import json
import logging
import uuid
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import TypeAdapter
from redis.asyncio import Redis
from redis.exceptions import ResponseError

from agent_protocol import Event, LivenessEvent, TurnStatusEvent

logger = logging.getLogger(__name__)

# A running turn's stream lives at least as long as its sandbox can (the group's
# defaultTimeoutSeconds is 3600), with a margin; a finished one an hour more, so a
# client that reconnects late still sees the end.
ACTIVE_TTL_S = 3 * 3600
FINISHED_TTL_S = 3600
# Stream id of the "running" status, below the runner's first batch (1-0 and up).
_RUNNING_ID = "0-1"
_FIELD = "events"
# Set on the entry that ends the stream.
_FINAL_FIELD = "final"

_events = TypeAdapter(list[Event])


@dataclass(frozen=True)
class StreamBatch:
    """One entry of a turn's event stream: a batch of events, as JSON.

    Attributes:
        id: Redis stream id; the SSE ``id:``, and what a client resumes after.
        events_json: The events, a JSON array of ``agent_protocol`` events.
        final: The entry ends the stream (a ``completed`` or ``failed`` status).
    """

    id: str
    events_json: str
    final: bool


def stream_key(turn_id: uuid.UUID) -> str:
    """Return the Redis key of a turn's event stream.

    Args:
        turn_id: Id of the turn.

    Returns:
        The key.
    """
    return f"turn:{turn_id}:events"


async def publish_events(
    redis: Redis, turn_id: uuid.UUID, events: Sequence[Event]
) -> int:
    """Append a runner's batch of events to the turn's stream, without duplicates.

    The batch becomes one stream entry whose id is ``<last seq + 1>-0``. Events
    the stream already has (``seq`` below its last entry's id) are dropped first,
    so a batch the runner resends after a lost response adds nothing twice, however
    it was split. Once the stream has ended, nothing more is added.

    Args:
        redis: Redis client.
        turn_id: Id of the turn.
        events: Events in ``seq`` order.

    Returns:
        How many events were added.
    """
    key = stream_key(turn_id)
    for _ in range(2):
        # decode_responses: ids and fields are str. redis-py's types say less.
        top: Any = await redis.xrevrange(key, count=1)
        after = int(top[0][0].split("-")[0]) if top else 0
        new = [event for event in events if event.seq + 1 > after]
        if not new:
            return 0
        try:
            async with redis.pipeline(transaction=True) as pipe:
                pipe.xadd(key, {_FIELD: _dump(new)}, id=f"{new[-1].seq + 1}-0")
                pipe.expire(key, ACTIVE_TTL_S)
                await pipe.execute()
        except ResponseError as exc:
            # Another request added past us in between; recompute once.
            if "equal or smaller" not in str(exc):
                raise
            continue
        return len(new)
    return 0


async def publish_status(
    redis: Redis,
    turn_id: uuid.UUID,
    status: Literal["running", "stopping", "completed", "failed"],
) -> None:
    """Add a ``turn_status`` event to the turn's stream; the API's own events.

    ``running`` goes first (id ``0-1``, before any runner batch). The others get an
    auto-generated id (a millisecond timestamp), which sorts after every runner
    batch, so ``publish_events`` drops any batch still in flight from then on: the
    runner of a ``stopping`` turn can't add to the stream. ``completed`` and
    ``failed`` also end the stream, and it expires ``FINISHED_TTL_S`` later;
    ``stopping`` doesn't end it. Ending a stream that has already ended adds
    nothing, so the end may be announced again safely. Status events carry
    ``seq`` 0.

    Args:
        redis: Redis client.
        turn_id: Id of the turn.
        status: The turn's new status.
    """
    key = stream_key(turn_id)
    payload = _dump([TurnStatusEvent(seq=0, status=status)])
    if status == "running":
        try:
            async with redis.pipeline(transaction=True) as pipe:
                pipe.xadd(key, {_FIELD: payload}, id=_RUNNING_ID)
                pipe.expire(key, ACTIVE_TTL_S)
                await pipe.execute()
        except ResponseError as exc:
            if "equal or smaller" not in str(exc):
                raise
        return
    if status == "stopping":
        async with redis.pipeline(transaction=True) as pipe:
            pipe.xadd(key, {_FIELD: payload})
            pipe.expire(key, ACTIVE_TTL_S)
            await pipe.execute()
        return
    top: Any = await redis.xrevrange(key, count=1)
    if top and top[0][1].get(_FINAL_FIELD) == "1":
        return
    async with redis.pipeline(transaction=True) as pipe:
        pipe.xadd(key, {_FIELD: payload, _FINAL_FIELD: "1"})
        pipe.expire(key, FINISHED_TTL_S)
        await pipe.execute()


async def read_events(
    redis: Redis, turn_id: uuid.UUID, *, after: str | None, block_ms: int
) -> AsyncIterator[StreamBatch | None]:
    """Follow a turn's stream from a point, until the entry that ends it.

    Replays what the stream has after ``after``, then waits for new entries.

    Args:
        redis: Redis client.
        turn_id: Id of the turn.
        after: Stream id to resume after (the client's ``Last-Event-ID``); None
            starts from the beginning.
        block_ms: Longest wait for new entries, in milliseconds. Keep it below
            the client's ``SOCKET_TIMEOUT_S``.

    Yields:
        Each entry in order, and None whenever ``block_ms`` passes with nothing
        new (send a keep-alive; check the stream still exists with
        ``stream_exists``).
    """
    key = stream_key(turn_id)
    last: str = after or "0-0"
    while True:
        response: Any = await redis.xread({key: last}, count=100, block=block_ms)
        if not response:
            yield None
            continue
        for entry_id, fields in response[0][1]:
            last = entry_id
            final = fields.get(_FINAL_FIELD) == "1"
            yield StreamBatch(id=entry_id, events_json=fields[_FIELD], final=final)
            if final:
                return


async def stream_exists(redis: Redis, turn_id: uuid.UUID) -> bool:
    """Check whether a turn's stream exists (it expires after the turn).

    Args:
        redis: Redis client.
        turn_id: Id of the turn.

    Returns:
        True if the stream has at least one entry.
    """
    return bool(await redis.exists(stream_key(turn_id)))


def status_batch_json(status: Literal["completed", "failed"]) -> str:
    """Build the JSON of a final status batch, for a stream that has expired.

    Args:
        status: How the turn ended.

    Returns:
        The events JSON, as ``StreamBatch.events_json`` carries it.
    """
    return _dump([TurnStatusEvent(seq=0, status=status)])


def liveness_batch_json(*, responsive: bool) -> str:
    """Build the JSON of a ``liveness`` batch, which the SSE route sends unstored.

    Args:
        responsive: Whether the runner has been heard from recently.

    Returns:
        The events JSON, as ``StreamBatch.events_json`` carries it.
    """
    return _dump([LivenessEvent(seq=0, responsive=responsive)])


def _dump(events: Sequence[Event]) -> str:
    return json.dumps(
        _events.dump_python(list(events), mode="json"), separators=(",", ":")
    )

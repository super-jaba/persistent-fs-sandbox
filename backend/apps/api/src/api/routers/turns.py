import asyncio
import uuid
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Header, HTTPException, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from redis.asyncio import Redis

from core.conversations import (
    TurnNotFoundError,
    announce_turn_stopped,
    get_turn,
    runner_responsive,
    stop_turn,
)
from core.infra.database.tables import (
    FINISHED_TURN_STATUSES,
    TurnStatus,
    TurnStopReason,
)
from core.streams import (
    liveness_batch_json,
    read_events,
    status_batch_json,
    stream_exists,
)

from api.auth.dependencies import CurrentUser, StreamingUser
from api.dependencies import RedisDep, SessionDep, ShortSessionDep
from api.responses import UNAUTHORIZED_RESPONSE, ValidationErrorResponse, error_response

router = APIRouter(prefix="/turns", tags=["turns"])

# Keep-alive comment interval, and how long one stream connection lasts: under
# the 240 s request limit of the ingress, so the client reconnects cleanly first.
_KEEPALIVE_MS = 15_000
_STREAM_SECONDS = 220
_RECONNECT_MS = 1000

_NOT_FOUND = error_response(
    "The turn doesn't exist or belongs to another user's conversation.",
    examples={"Turn not found": "Turn 0196f7a2-5c1e-7b3a-9d4f-2a6b8c0e1f35 not found."},
)
_MALFORMED_ID = error_response(
    "The turn id is malformed.",
    model=ValidationErrorResponse,
    examples={
        "Malformed id": [
            {
                "type": "uuid_parsing",
                "loc": ["path", "turn_id"],
                "msg": "Input should be a valid UUID",
            }
        ]
    },
)


class TurnResponse(BaseModel):
    """One message sent to a conversation and the agent's work on it."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID = Field(
        description="Unique identifier of the turn.",
        examples=["0196f7a2-5c1e-7b3a-9d4f-2a6b8c0e1f35"],
    )
    conversation_id: uuid.UUID = Field(
        description="Conversation the turn belongs to.",
        examples=["0196f7a1-0b2c-7d4e-8f6a-1b3c5d7e9f02"],
    )
    status: Literal["starting", "running", "stopping", "completed", "failed"] = Field(
        description="`starting` until the agent has been set up, `running` while "
        "it works, then `completed`. A turn that fails or is stopped while "
        "`running` is `stopping` until the agent's work has fully stopped, then "
        "`failed`; one stopped while `starting` is `failed` at once, since the "
        "agent hadn't done anything yet. A conversation has at most one "
        "`starting`, `running` or `stopping` turn.",
        examples=["running"],
    )
    prompt: str = Field(
        description="The message the user sent.",
        examples=["Add a 'Total' column to report.xlsx."],
    )
    stop_reason: str | None = Field(
        description="Why a stopping or failed turn stopped; null otherwise. "
        "`timeout`: it ran past the time limit. `lost`: the agent stopped "
        "responding. `log_unavailable`: its progress couldn't be saved, so it was "
        "stopped. `history_unavailable`: the earlier conversation couldn't be "
        "loaded, so it never started. `cancelled`: it was stopped on request. "
        "`error`: anything else.",
        examples=[None],
    )
    result_subtype: str | None = Field(
        description="How the agent finished, e.g. `success`, or "
        "`error_max_turns` when it ran out of steps; null if it never finished.",
        examples=["success"],
    )
    usage: dict[str, Any] | None = Field(
        description="Model token usage of the turn, as reported when it finished; "
        "null before that.",
        examples=[{"input_tokens": 1520, "output_tokens": 830}],
    )
    started_at: datetime = Field(
        description="When the message was sent, as an ISO 8601 timestamp with a "
        "UTC offset.",
        examples=["2026-11-10T17:08:00Z"],
    )
    finished_at: datetime | None = Field(
        description="When the turn completed or failed, as an ISO 8601 timestamp "
        "with a UTC offset; null while it is in progress or stopping.",
        examples=["2026-11-10T17:09:12Z"],
    )


@router.get(
    "/{turn_id}",
    summary="Get a turn",
    response_description="The turn's current status and, once it has finished, "
    "its result.",
    responses={
        status.HTTP_401_UNAUTHORIZED: UNAUTHORIZED_RESPONSE,
        status.HTTP_404_NOT_FOUND: _NOT_FOUND,
        status.HTTP_422_UNPROCESSABLE_CONTENT: _MALFORMED_ID,
    },
)
async def get_turn_route(
    turn_id: uuid.UUID, user: CurrentUser, session: SessionDep
) -> TurnResponse:
    """Get a turn of one of the current user's conversations.

    Poll this to follow a turn when the live event stream isn't available. Once
    `status` is `completed` or `failed`, list the conversation's messages to see
    what the agent did.

    Requires an access token, sent as `Authorization: Bearer <access_token>`.
    """
    try:
        turn = await get_turn(session, turn_id=turn_id, user_id=user.id)
    except TurnNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc
    return TurnResponse.model_validate(turn)


@router.post(
    "/{turn_id}/stop",
    summary="Stop a turn",
    response_description="The turn, now `stopping`, or `failed` if the agent "
    "hadn't started yet; or as it was, if it had already stopped or finished.",
    responses={
        status.HTTP_401_UNAUTHORIZED: UNAUTHORIZED_RESPONSE,
        status.HTTP_404_NOT_FOUND: _NOT_FOUND,
        status.HTTP_422_UNPROCESSABLE_CONTENT: _MALFORMED_ID,
    },
)
async def stop_turn_route(
    turn_id: uuid.UUID, user: CurrentUser, session: SessionDep, redis: RedisDep
) -> TurnResponse:
    """Stop a turn of one of the current user's conversations that is in progress.

    The turn gets `stop_reason` `cancelled`. If the agent hadn't started
    working yet (the turn is `starting`), the turn is `failed` at once and the
    conversation can take a new message right away. Otherwise it becomes
    `stopping`, the agent stops working, and it becomes `failed` once everything
    it started has stopped, usually within a minute; only then can the
    conversation take a new message. Stopping a turn that is already stopping or
    has finished changes nothing.

    Requires an access token, sent as `Authorization: Bearer <access_token>`.
    """
    try:
        turn = await get_turn(session, turn_id=turn_id, user_id=user.id)
        stopped = await stop_turn(
            session, turn_id=turn.id, stop_reason=TurnStopReason.CANCELLED
        )
    except TurnNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc
    if stopped is not None:
        await announce_turn_stopped(redis, stopped)
    # stop_turn refreshed the same object whether or not it changed it.
    return TurnResponse.model_validate(turn)


_EVENTS_EXAMPLE = (
    "retry: 1000\n\n"
    "id: 0-1\nevent: events\n"
    'data: {"events":[{"seq":0,"type":"turn_status","status":"running"}]}\n\n'
    "id: 4-0\nevent: events\n"
    'data: {"events":[{"seq":2,"type":"tool_start","tool_use_id":"toolu_01",'
    '"name":"Write"},{"seq":3,"type":"tool_input_delta","tool_use_id":"toolu_01",'
    '"partial_json":"{\\"file_path\\":"}]}\n\n'
    ": keep-alive\n\n"
)


@router.get(
    "/{turn_id}/events",
    summary="Follow a turn live",
    response_class=StreamingResponse,
    response_description="A server-sent event stream of the turn's live events.",
    responses={
        status.HTTP_200_OK: {
            "content": {
                "text/event-stream": {
                    "schema": {"type": "string"},
                    "example": _EVENTS_EXAMPLE,
                }
            },
        },
        status.HTTP_401_UNAUTHORIZED: UNAUTHORIZED_RESPONSE,
        status.HTTP_404_NOT_FOUND: _NOT_FOUND,
        status.HTTP_422_UNPROCESSABLE_CONTENT: _MALFORMED_ID,
    },
)
async def stream_turn_events_route(
    turn_id: uuid.UUID,
    user: StreamingUser,
    session: ShortSessionDep,
    redis: RedisDep,
    last_event_id: Annotated[
        str | None,
        Header(
            alias="Last-Event-ID",
            description="Id of the last message received; the stream resumes "
            "right after it.",
        ),
    ] = None,
) -> StreamingResponse:
    """Follow a turn of one of the current user's conversations as it happens.

    Returns a [server-sent event](https://html.spec.whatwg.org/multipage/server-sent-events.html)
    stream. Each message has `event: events`, an `id:`, and `data:` holding
    `{"events": [...]}`: the turn's live events in order, each with a `type`:

    - `turn_status`: `running` when the agent starts; `stopping` when the turn
      failed or was stopped and the agent's work is being stopped; `completed` or
      `failed` when the turn ends, after which the stream closes;
    - `text_delta` (`text`): a piece of the agent's reply as it is written;
    - `tool_start` (`tool_use_id`, `name`): the agent started a tool call;
    - `tool_input_delta` (`tool_use_id`, `partial_json`): the next piece of the
      tool call's input; joined in order, the pieces form its JSON input;
    - `tool_result` (`tool_use_id`, `content`, `is_error`, `truncated`): the tool's
      result, shortened when long;
    - `gap` (`dropped`): some events were skipped; rely on the saved messages;
    - `liveness` (`responsive`): `false` when the agent has been silent for a
      while, so it may be taking longer than usual; `true` when it is heard from
      again. These messages have no `id:`.

    Live events are a preview: once the turn has ended, list the conversation's
    messages for the full, saved history. A stream connection lasts a few
    minutes; reconnect with the last `id:` received in `Last-Event-ID` to carry
    on without missing or repeating messages. Lines starting with `:` are
    keep-alives. For a turn that ended a while ago, the stream holds only its
    final `turn_status`.

    Requires an access token, sent as `Authorization: Bearer <access_token>`
    (use a streaming `fetch`, since a browser's `EventSource` can't send it).
    """
    try:
        turn = await get_turn(session, turn_id=turn_id, user_id=user.id)
    except TurnNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc
    finished = turn.status if turn.status in FINISHED_TURN_STATUSES else None
    return StreamingResponse(
        _sse(redis, turn_id, after=last_event_id, finished=finished),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


async def _sse(
    redis: Redis, turn_id: uuid.UUID, *, after: str | None, finished: TurnStatus | None
) -> AsyncIterator[str]:
    yield f"retry: {_RECONNECT_MS}\n\n"
    if finished is not None and not await stream_exists(redis, turn_id):
        # The stream has expired: just tell how the turn ended.
        final = "completed" if finished == TurnStatus.COMPLETED else "failed"
        yield _message(None, status_batch_json(final))
        return
    loop = asyncio.get_running_loop()
    deadline = loop.time() + _STREAM_SECONDS
    seen = after is not None
    # What the client was last told; it assumes responsive until told otherwise.
    responsive = True
    async for batch in read_events(redis, turn_id, after=after, block_ms=_KEEPALIVE_MS):
        if batch is None:
            # A stream that existed and is gone has expired (the client
            # reconnects and gets the final status); before the turn starts
            # running there is none yet, so keep waiting.
            if seen and not await stream_exists(redis, turn_id):
                return
            if await runner_responsive(redis, turn_id) != responsive:
                responsive = not responsive
                yield _message(None, liveness_batch_json(responsive=responsive))
            yield ": keep-alive\n\n"
        else:
            seen = True
            yield _message(batch.id, batch.events_json)
            if batch.final:
                return
            if not responsive and await runner_responsive(redis, turn_id):
                responsive = True
                yield _message(None, liveness_batch_json(responsive=True))
        if loop.time() >= deadline:
            return


def _message(event_id: str | None, events_json: str) -> str:
    head = f"id: {event_id}\n" if event_id is not None else ""
    return f'{head}event: events\ndata: {{"events":{events_json}}}\n\n'

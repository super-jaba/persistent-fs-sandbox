"""Routes a turn's runner calls from its sandbox; left out of the public docs.

Every call carries the proxy's ``X-Sandbox-Auth`` header (checked for the whole
router) and the turn token as ``Authorization: Bearer``. Statuses follow the
runner contract in ``agent_protocol.routes``: 401/403 mean a bug in auth, 409
means the turn is no longer running (stopping, or finished; or, on the check-in,
stopped before it started) and the runner must stop. A session mismatch is a 422:
the turn is still running, so the runner must report it, not just stop.
"""

import json
import uuid
from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse

from agent_protocol import (
    NDJSON_MEDIA_TYPE,
    SESSION_ENTRIES,
    TURN_COMPLETE,
    TURN_ENTRIES,
    TURN_EVENTS,
    TURN_HEARTBEAT,
    TURN_START,
    EntryAck,
    EntryBatch,
    EventBatch,
    TurnResult,
)
from core.conversations import (
    InvalidSessionIdError,
    InvalidTurnTokenError,
    SessionMismatchError,
    TurnNotActiveError,
    announce_turn_end,
    announce_turn_running,
    announce_turn_stopping,
    authorize_turn_events,
    complete_turn,
    ingest_entries,
    load_entries,
    set_turn_running,
)
from core.infra.database.tables import TurnStatus, TurnStopReason
from core.streams import publish_events, record_heartbeat

from api.auth.sandbox import TurnToken, require_sandbox_auth
from api.dependencies import (
    AzureDep,
    DbDep,
    LaunchConfigDep,
    RedisDep,
    SessionDep,
    ShortSessionDep,
)

router = APIRouter(
    tags=["internal"],
    include_in_schema=False,
    dependencies=[Depends(require_sandbox_auth)],
)


def _http(exc: Exception) -> HTTPException:
    match exc:
        case InvalidTurnTokenError():
            return HTTPException(status.HTTP_403_FORBIDDEN, str(exc))
        case TurnNotActiveError():
            return HTTPException(status.HTTP_409_CONFLICT, str(exc))
        case InvalidSessionIdError() | SessionMismatchError():
            return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc))
    raise TypeError(f"No status for {type(exc).__name__}") from exc


async def _ndjson(entries: AsyncIterator[dict[str, Any]]) -> AsyncIterator[str]:
    async for entry in entries:
        yield json.dumps(entry, separators=(",", ":")) + "\n"


@router.post(TURN_START, status_code=status.HTTP_204_NO_CONTENT)
async def check_in_turn(
    turn_id: uuid.UUID,
    token: TurnToken,
    session: SessionDep,
    redis: RedisDep,
    config: LaunchConfigDep,
) -> None:
    """Let the runner start the agent; it checks in before the agent does anything.

    The turn becomes running and its live stream opens. A 409 means it was
    stopped first: the runner must exit without starting the agent. The turn's
    deadline comes from the API's own time limit, never from the runner.
    """
    if config is None:
        # Nothing launches turns without it; a runner calling here is a leftover.
        raise HTTPException(status.HTTP_409_CONFLICT, "Turns can't run here.")
    try:
        turn = await set_turn_running(
            session, turn_id=turn_id, token=token, timeout_s=config.timeout_s
        )
    except (InvalidTurnTokenError, TurnNotActiveError) as exc:
        raise _http(exc) from exc
    await announce_turn_running(redis, turn)


@router.get(SESSION_ENTRIES)
async def load_session_entries(
    session_id: str,
    token: TurnToken,
    session: ShortSessionDep,
    db: DbDep,
    azure: AzureDep,
) -> StreamingResponse:
    """Stream a session's saved transcript for the SDK's resume, one entry per line."""
    try:
        entries = await load_entries(
            session, db, azure.transcripts, session_id=session_id, token=token
        )
    except (InvalidSessionIdError, InvalidTurnTokenError) as exc:
        raise _http(exc) from exc
    # The checks' session closes before the body is sent; the entries are read a
    # page at a time, so no connection waits on the runner reading them.
    return StreamingResponse(_ndjson(entries), media_type=NDJSON_MEDIA_TYPE)


@router.post(TURN_ENTRIES)
async def save_turn_entries(
    turn_id: uuid.UUID,
    batch: EntryBatch,
    token: TurnToken,
    session: SessionDep,
    azure: AzureDep,
) -> EntryAck:
    """Save a save point's transcript entries; the response is the ack."""
    try:
        stored = await ingest_entries(
            session,
            azure.transcripts,
            turn_id=turn_id,
            token=token,
            session_id=str(batch.session_id),
            entries=batch.entries,
        )
    except (
        InvalidSessionIdError,
        InvalidTurnTokenError,
        TurnNotActiveError,
        SessionMismatchError,
    ) as exc:
        raise _http(exc) from exc
    return EntryAck(stored=stored)


@router.post(TURN_COMPLETE, status_code=status.HTTP_204_NO_CONTENT)
async def complete_turn_route(
    turn_id: uuid.UUID,
    result: TurnResult,
    token: TurnToken,
    session: SessionDep,
    redis: RedisDep,
) -> None:
    """Record the result the runner reports and announce it.

    A completed turn's stream ends here. A failed one is stopping until the
    recovery loop has deleted its sandbox, which it does for both.
    """
    try:
        turn = await complete_turn(
            session,
            turn_id=turn_id,
            token=token,
            # The protocol enums carry core's values.
            status=TurnStatus(result.status.value),
            session_id=str(result.session_id) if result.session_id else None,
            stop_reason=(
                TurnStopReason(result.stop_reason.value) if result.stop_reason else None
            ),
            result_subtype=result.result_subtype,
            usage=result.usage,
        )
    except (InvalidSessionIdError, InvalidTurnTokenError, TurnNotActiveError) as exc:
        raise _http(exc) from exc
    if turn.status == TurnStatus.COMPLETED:
        await announce_turn_end(redis, turn.id, turn.status)
    else:
        await announce_turn_stopping(redis, turn.id)


@router.post(TURN_EVENTS, status_code=status.HTTP_204_NO_CONTENT)
async def publish_turn_events(
    turn_id: uuid.UUID, batch: EventBatch, token: TurnToken, db: DbDep, redis: RedisDep
) -> None:
    """Add a batch of live events to the turn's stream; never writes to the database.

    The token is checked against the hash cached at launch; the database is read
    only when the cache has none. A resent batch adds nothing twice.
    """
    try:
        await authorize_turn_events(redis, db, turn_id=turn_id, token=token)
    except (InvalidTurnTokenError, TurnNotActiveError) as exc:
        raise _http(exc) from exc
    await publish_events(redis, turn_id, batch.events)


@router.post(TURN_HEARTBEAT, status_code=status.HTTP_204_NO_CONTENT)
async def record_turn_heartbeat(
    turn_id: uuid.UUID, token: TurnToken, db: DbDep, redis: RedisDep
) -> None:
    """Record that the turn's runner is alive; never writes to the database.

    The token is checked like the events route's. A stopping turn's runner gets
    409 once its cached token is dropped.
    """
    try:
        await authorize_turn_events(redis, db, turn_id=turn_id, token=token)
    except (InvalidTurnTokenError, TurnNotActiveError) as exc:
        raise _http(exc) from exc
    await record_heartbeat(redis, turn_id)

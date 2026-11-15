import json
import logging
import uuid
from collections.abc import AsyncIterator, Mapping, Sequence
from datetime import timedelta
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from core.infra.azure import AzureInfra
from core.infra.database import DatabaseSessionManager
from core.infra.database.tables import (
    ACTIVE_TURN_STATUSES,
    FINISHED_TURN_STATUSES,
    Conversation,
    EntryKind,
    SandboxPrewarm,
    SessionEntry,
    Turn,
    TurnStatus,
    TurnStopReason,
    Workspace,
    WorkspaceStatus,
)
from core.infra.storage import TranscriptBlobStore
from core.workspaces import ensure_workspace_storage

from .entries import encode_entry, entry_key, entry_kind, payload_path, stores_inline
from .errors import (
    ConversationNotFoundError,
    InvalidPromptError,
    InvalidSessionIdError,
    InvalidTurnTokenError,
    SessionMismatchError,
    TurnInProgressError,
    TurnNotActiveError,
    TurnNotFoundError,
)
from .models import Message
from .prewarm import PREWARM_IDLE_S, take_prewarm
from .tokens import new_turn_token, token_matches

logger = logging.getLogger(__name__)

MAX_PROMPT_LENGTH = 100_000
# Entry kinds the chat UI shows; meta, sidechain and bookkeeping entries are not.
MESSAGE_KINDS = (
    EntryKind.USER,
    EntryKind.ASSISTANT,
    EntryKind.TOOL_RESULT,
    EntryKind.COMPACT_BOUNDARY,
    EntryKind.COMPACT_SUMMARY,
)
# Name of the partial unique index on turns that is the turn lock.
_TURN_LOCK_INDEX = "uq_turns_one_active_per_conversation"
# The same for prewarms: at most one under way per conversation.
_PREWARM_LOCK_INDEX = "uq_sandbox_prewarms_one_live_per_conversation"
# A starting turn's deadline: launches, retried while it lasts, have this long to
# get the runner going.
LAUNCH_BUDGET_S = 600
# Once launched, the runner has this long to check in; it does so within seconds
# of starting, before anything slow such as loading the history.
CHECK_IN_S = 60
# First look at a running turn: the runner heartbeats from its check-in on, so by
# then a live one has a fresh heartbeat.
FIRST_CHECK_S = 60
# A running turn's deadline is its time limit plus this, so the runner's own
# timeout normally ends it first.
HARD_GRACE_S = 120
# Rows read per short session while streaming a transcript.
_LOAD_BATCH_SIZE = 100


async def create_conversation(
    session: AsyncSession, infra: AzureInfra, *, owner_id: uuid.UUID
) -> Conversation:
    """Create a conversation with its own workspace and the workspace's storage.

    The storage is created up front so files can be uploaded before the first
    message. Both rows are committed before it is, so if creating it fails the
    next ``ensure_workspace_storage`` call can finish it.

    Args:
        session: Session to write with. It is committed.
        infra: Azure clients to create the storage with.
        owner_id: Id of the user who will own the conversation.

    Returns:
        The conversation.
    """
    workspace = Workspace(owner_id=owner_id)
    session.add(workspace)
    await session.flush()
    conversation = Conversation(owner_id=owner_id, workspace_id=workspace.id)
    session.add(conversation)
    await session.commit()
    logger.info(
        "Created conversation %s (workspace=%s) for user %s",
        conversation.id,
        workspace.id,
        owner_id,
    )
    await ensure_workspace_storage(session, infra, workspace_id=workspace.id)
    return conversation


async def get_conversation(
    session: AsyncSession, *, conversation_id: uuid.UUID, user_id: uuid.UUID
) -> Conversation:
    """Fetch a conversation owned by a user, whose workspace is active.

    Args:
        session: Session to read with.
        conversation_id: Id of the conversation.
        user_id: Id of the user who must own it.

    Returns:
        The conversation.

    Raises:
        ConversationNotFoundError: If it doesn't exist, belongs to another user, or
            its workspace is being or has been deleted.
    """
    logger.debug("Getting conversation %s for user %s", conversation_id, user_id)
    conversation = await session.scalar(
        select(Conversation)
        .join(Workspace, Workspace.id == Conversation.workspace_id)
        .where(
            Conversation.id == conversation_id,
            Conversation.owner_id == user_id,
            Workspace.status == WorkspaceStatus.ACTIVE,
        )
    )
    if conversation is None:
        raise ConversationNotFoundError(f"Conversation {conversation_id} not found.")
    return conversation


async def start_turn(
    session: AsyncSession,
    *,
    conversation_id: uuid.UUID,
    user_id: uuid.UUID,
    prompt: str,
) -> Turn:
    """Record a new user message as a ``starting`` turn.

    The turn lock (a partial unique index) admits one active turn per
    conversation, so concurrent calls can't both succeed. The turn has no runner
    token yet; ``set_turn_launched`` issues one when it is launched. The turn is
    due at once: a recovery loop claims it and launches it (``ring_launch`` wakes
    one sooner). It must be launched within ``LAUNCH_BUDGET_S``, or the recovery
    loop fails it.

    In the same transaction, the turn adopts the conversation's prewarm if it is
    being created or ready and has time left (``take_prewarm``): the turn then
    gets the id its sandbox is labelled with, and the launch uses that sandbox.

    Args:
        session: Session to write with. It is committed on success.
        conversation_id: Id of the conversation.
        user_id: Id of the user who must own it.
        prompt: The user's message, at most ``MAX_PROMPT_LENGTH`` characters.

    Returns:
        The turn.

    Raises:
        InvalidPromptError: If ``prompt`` is blank or too long.
        ConversationNotFoundError: If the conversation isn't the user's or its
            workspace is gone.
        TurnInProgressError: If the conversation already has an active turn.
    """
    if not prompt.strip():
        raise InvalidPromptError("Prompt must not be empty.")
    if len(prompt) > MAX_PROMPT_LENGTH:
        raise InvalidPromptError(
            f"Prompt must be at most {MAX_PROMPT_LENGTH} characters."
        )
    conversation = await get_conversation(
        session, conversation_id=conversation_id, user_id=user_id
    )

    prewarmed_id = await take_prewarm(session, conversation_id=conversation.id)
    turn = Turn(
        conversation_id=conversation.id,
        prompt=prompt,
        deadline_at=func.now() + timedelta(seconds=LAUNCH_BUDGET_S),
        check_at=func.now(),
    )
    if prewarmed_id is not None:
        turn.id = prewarmed_id
    session.add(turn)
    try:
        await session.flush()
    except IntegrityError as exc:
        await session.rollback()
        if _TURN_LOCK_INDEX in str(exc.orig):
            raise TurnInProgressError(
                f"Conversation {conversation_id} already has a turn in progress."
            ) from exc
        raise
    # Load the server-computed times before committing, like _commit_turn.
    await session.refresh(turn)
    await session.commit()
    logger.info(
        "Started turn %s in conversation %s%s",
        turn.id,
        conversation_id,
        " (prewarmed)" if prewarmed_id is not None else "",
    )
    return turn


async def request_prewarm(
    session: AsyncSession, *, conversation_id: uuid.UUID, user_id: uuid.UUID
) -> SandboxPrewarm | None:
    """Queue a sandbox for the conversation's next turn, so it starts sooner.

    For when the user starts typing. Does nothing while the conversation has an
    active turn, or a prewarm already under way (a partial unique index admits
    one at a time). The prewarm is due at once: a recovery loop creates its
    sandbox (``ring_launch`` wakes one sooner). One no turn adopts within
    ``PREWARM_IDLE_S`` is given up and its sandbox deleted.

    Args:
        session: Session to write with. It is committed when a prewarm is queued.
        conversation_id: Id of the conversation.
        user_id: Id of the user who must own it.

    Returns:
        The prewarm queued, or None if none was.

    Raises:
        ConversationNotFoundError: If the conversation isn't the user's or its
            workspace is gone.
    """
    conversation = await get_conversation(
        session, conversation_id=conversation_id, user_id=user_id
    )
    if await get_active_turn(session, conversation_id=conversation.id) is not None:
        return None
    prewarm = SandboxPrewarm(
        conversation_id=conversation.id,
        expires_at=func.now() + timedelta(seconds=PREWARM_IDLE_S),
        check_at=func.now(),
    )
    session.add(prewarm)
    try:
        await session.flush()
    except IntegrityError as exc:
        await session.rollback()
        if _PREWARM_LOCK_INDEX in str(exc.orig):
            return None
        raise
    await session.commit()
    logger.info("Queued prewarm %s in conversation %s", prewarm.id, conversation_id)
    return prewarm


async def set_turn_launched(
    session: AsyncSession, *, turn_id: uuid.UUID, sandbox_id: str
) -> tuple[Turn, str]:
    """Issue a ``starting`` turn's runner token, once its sandbox exists.

    Call it before writing ``turn.json``: the token goes into it. Issuing the
    token here rather than in ``start_turn`` means whoever launches the turn holds
    it, and each launch gets its own. The turn stays ``starting`` until the runner
    checks in (``set_turn_running``), which it must do within ``CHECK_IN_S``, or
    the recovery loop fails the turn.

    Args:
        session: Session to write with. It is committed on success.
        turn_id: Id of the turn.
        sandbox_id: Id of the sandbox created for the turn.

    Returns:
        The turn, and the bearer token for its runner. The token is not stored and
        can't be recovered later.

    Raises:
        TurnNotFoundError: If no turn has this id.
        TurnNotActiveError: If the turn isn't ``starting`` (it was stopped).
    """
    token, token_hash = new_turn_token()
    check_in_by = func.now() + timedelta(seconds=CHECK_IN_S)
    turn = await session.scalar(
        update(Turn)
        .where(Turn.id == turn_id, Turn.status == TurnStatus.STARTING)
        .values(
            sandbox_id=sandbox_id,
            token_hash=token_hash,
            deadline_at=check_in_by,
            check_at=check_in_by,
        )
        .returning(Turn)
        .execution_options(populate_existing=True)
    )
    if turn is None:
        if await session.get(Turn, turn_id) is None:
            raise TurnNotFoundError(f"Turn {turn_id} not found.")
        raise TurnNotActiveError(f"Turn {turn_id} is not starting.")
    await session.commit()
    logger.info("Turn %s is launched in sandbox %s", turn_id, sandbox_id)
    return turn, token


async def set_turn_running(
    session: AsyncSession, *, turn_id: uuid.UUID, token: str, timeout_s: int
) -> Turn:
    """Let a turn's runner start the agent: its check-in.

    The runner checks in before the agent does anything, so a turn that is still
    ``starting`` has never changed the workspace. This takes the same locks as
    ``stop_turn``, so of a check-in and a stop at the same moment, exactly one
    wins: either the turn runs and a stop then waits for its sandbox to be gone,
    or it was stopped and the runner is turned away. Repeating a check-in that
    succeeded changes nothing, so the runner can retry one whose response it
    lost.

    Sets the turn's deadline to ``timeout_s`` plus ``HARD_GRACE_S`` from now; the
    recovery loop first looks at it ``FIRST_CHECK_S`` from now.

    Args:
        session: Session to write with. It is committed when the turn changes.
        turn_id: Id of the turn.
        token: The runner's turn token.
        timeout_s: The turn's time limit (``TurnSpec.timeout_s``), in seconds.

    Returns:
        The running turn.

    Raises:
        InvalidTurnTokenError: If the turn doesn't exist or the token isn't its.
        TurnNotActiveError: If the turn is neither ``starting`` nor ``running``:
            it was stopped, or has finished.
    """
    turn, _ = await _lock_turn_with_token(session, turn_id=turn_id, token=token)
    if turn.status == TurnStatus.RUNNING:
        return turn
    if turn.status != TurnStatus.STARTING:
        raise TurnNotActiveError(f"Turn {turn_id} was stopped before it started.")
    turn.status = TurnStatus.RUNNING
    turn.deadline_at = func.now() + timedelta(seconds=timeout_s + HARD_GRACE_S)
    turn.check_at = func.now() + timedelta(seconds=FIRST_CHECK_S)
    await _commit_turn(session, turn)
    logger.info("Turn %s is running", turn_id)
    return turn


async def get_turn(
    session: AsyncSession, *, turn_id: uuid.UUID, user_id: uuid.UUID
) -> Turn:
    """Fetch a turn of a conversation owned by a user.

    Args:
        session: Session to read with.
        turn_id: Id of the turn.
        user_id: Id of the user who must own its conversation.

    Returns:
        The turn.

    Raises:
        TurnNotFoundError: If it doesn't exist or belongs to another user.
    """
    logger.debug("Getting turn %s for user %s", turn_id, user_id)
    turn = await session.scalar(
        select(Turn)
        .join(Conversation, Conversation.id == Turn.conversation_id)
        .where(Turn.id == turn_id, Conversation.owner_id == user_id)
    )
    if turn is None:
        raise TurnNotFoundError(f"Turn {turn_id} not found.")
    return turn


async def get_active_turn(
    session: AsyncSession, *, conversation_id: uuid.UUID
) -> Turn | None:
    """Fetch the conversation's active turn (``starting``, ``running`` or
    ``stopping``), if it has one.

    The turn lock guarantees there is at most one. Ownership isn't checked: get
    the conversation with ``get_conversation`` first.

    Args:
        session: Session to read with.
        conversation_id: Id of the conversation.

    Returns:
        The active turn, or None when the conversation is idle.
    """
    return await session.scalar(
        select(Turn).where(
            Turn.conversation_id == conversation_id,
            Turn.status.in_(ACTIVE_TURN_STATUSES),
        )
    )


async def check_turn_token(
    session: AsyncSession, *, turn_id: uuid.UUID, token: str
) -> Turn:
    """Check that a runner's token belongs to a running turn, without writing.

    For calls that must stay cheap, such as live events: one read by primary key,
    no locks. A turn can finish right after this returns, so don't use it to
    guard writes; ``ingest_entries`` and ``complete_turn`` lock instead.

    Args:
        session: Session to read with.
        turn_id: Id of the turn the runner works on.
        token: The runner's turn token.

    Returns:
        The turn.

    Raises:
        InvalidTurnTokenError: If the turn doesn't exist or the token isn't its.
        TurnNotActiveError: If the turn isn't ``running``.
    """
    turn = await session.get(Turn, turn_id)
    # Token first, so a caller without it learns nothing about the turn.
    if turn is None or not token_matches(token, turn.token_hash):
        raise InvalidTurnTokenError(f"Not allowed to write to turn {turn_id}.")
    if turn.status != TurnStatus.RUNNING:
        raise TurnNotActiveError(f"Turn {turn_id} is not running.")
    return turn


async def ingest_entries(
    session: AsyncSession,
    payloads: TranscriptBlobStore,
    *,
    turn_id: uuid.UUID,
    token: str,
    session_id: str,
    entries: Sequence[Mapping[str, Any]],
) -> int:
    """Save transcript entries from a turn's runner; returning is the ack.

    Entries already saved (same ``entry_key``, also within the batch) are
    skipped, so a runner may resend freely. New ones get consecutive ``seq``
    numbers in batch order, assigned under the conversation row lock, so there
    are no gaps. Entries too large for Postgres go to ``payloads`` first, before
    the lock is taken and with no connection held. Sets the
    conversation's ``session_id`` on the first save, in the same transaction.

    A ``stopping`` turn still takes saves: one under way when the user stops the
    turn is kept. Saves are refused only once the turn has finished, which for a
    stopped turn is after its sandbox is gone, so no runner is left to send any.

    Args:
        session: Session to write with. It is committed on success.
        payloads: Store for entries too large to keep inline.
        turn_id: Id of the turn the runner works on.
        token: The runner's turn token.
        session_id: Claude session UUID the entries belong to.
        entries: Transcript objects in file order.

    Returns:
        How many entries were newly stored.

    Raises:
        InvalidSessionIdError: If ``session_id`` is not a UUID.
        InvalidTurnTokenError: If the turn doesn't exist or the token isn't its.
        TurnNotActiveError: If the turn isn't ``running`` or ``stopping``.
        SessionMismatchError: If the conversation has another session id.
    """
    session_id = _parse_session_id(session_id)
    keyed: dict[str, Mapping[str, Any]] = {}
    for entry in entries:
        keyed.setdefault(entry_key(entry), entry)
    large = {
        key: encoded
        for key, entry in keyed.items()
        if not stores_inline(encoded := encode_entry(entry))
    }
    if large:
        await _put_payloads(
            session, payloads, turn_id=turn_id, token=token, blobs=large
        )

    turn, conversation = await _lock_turn_with_token(
        session, turn_id=turn_id, token=token
    )
    if turn.status not in (TurnStatus.RUNNING, TurnStatus.STOPPING):
        raise TurnNotActiveError(f"Turn {turn_id} is not running.")
    _claim_session_id(conversation, session_id)
    if keyed:
        existing = set(
            await session.scalars(
                select(SessionEntry.entry_key).where(
                    SessionEntry.conversation_id == conversation.id,
                    SessionEntry.entry_key.in_(keyed),
                )
            )
        )
        for key in existing:
            del keyed[key]

    last_seq = await session.scalar(
        select(func.coalesce(func.max(SessionEntry.seq), 0)).where(
            SessionEntry.conversation_id == conversation.id
        )
    )
    rows: list[SessionEntry] = []
    for seq, (key, entry) in enumerate(keyed.items(), start=(last_seq or 0) + 1):
        row = SessionEntry(
            conversation_id=conversation.id,
            turn_id=turn.id,
            seq=seq,
            entry_key=key,
            kind=entry_kind(entry),
        )
        if key in large:
            row.payload_ref = payload_path(conversation.id, key)
        else:
            row.data = dict(entry)
        rows.append(row)

    session.add_all(rows)
    await session.commit()
    logger.info("Turn %s: stored %d of %d entries", turn_id, len(rows), len(entries))
    return len(rows)


async def load_entries(
    session: AsyncSession,
    db: DatabaseSessionManager,
    payloads: TranscriptBlobStore,
    *,
    session_id: str,
    token: str,
) -> AsyncIterator[dict[str, Any]]:
    """Check a runner may resume a session, then stream its saved transcript.

    Every check runs on ``session`` before this returns, so the caller can map
    errors to a response before it starts streaming. The result reads the entries
    a page at a time, each in a short session of its own on ``db``, so no
    connection is held while the runner reads them; ``session`` may be closed
    before iterating.

    Args:
        session: Session to check with.
        db: Database to read the entries on while iterating.
        payloads: Store holding entries too large to keep inline.
        session_id: Claude session UUID to load.
        token: The runner's turn token.

    Returns:
        An async iterator over the entries in ``seq`` order, each as it was
        saved.

    Raises:
        InvalidSessionIdError: If ``session_id`` is not a UUID.
        InvalidTurnTokenError: If no conversation has this session, or the token
            isn't that of its running turn.
    """
    session_id = _parse_session_id(session_id)
    conversation = await session.scalar(
        select(Conversation).where(Conversation.session_id == session_id)
    )
    turn = (
        await session.scalar(
            select(Turn).where(
                Turn.conversation_id == conversation.id,
                Turn.status == TurnStatus.RUNNING,
            )
        )
        if conversation is not None
        else None
    )
    if turn is None or not token_matches(token, turn.token_hash):
        raise InvalidTurnTokenError(f"Not allowed to load session {session_id}.")
    logger.info("Turn %s: loading session %s", turn.id, session_id)
    return _stream_entries(db, payloads, conversation_id=turn.conversation_id)


async def complete_turn(
    session: AsyncSession,
    *,
    turn_id: uuid.UUID,
    token: str,
    status: TurnStatus,
    session_id: str | None = None,
    stop_reason: TurnStopReason | None = None,
    result_subtype: str | None = None,
    usage: dict[str, Any] | None = None,
) -> Turn:
    """Record the result a turn's runner reports and finish the turn.

    ``completed`` is stored as is. ``failed`` is stored as ``stopping``, with the
    result kept: the recovery loop makes it ``failed`` once the sandbox is gone,
    since a tool the runner started may still be running there. Either way the
    recovery loop is due to look at the turn at once, and deletes the sandbox; the
    caller only announces the new status.

    The conversation's ``session_id`` is never set here, only by
    ``ingest_entries``: a session with no saved entries can't be resumed, and
    pinning it would reject the fresh session the next turn starts.

    Args:
        session: Session to write with. It is committed on success.
        turn_id: Id of the turn.
        token: The runner's turn token.
        status: ``completed`` or ``failed``.
        session_id: Claude session UUID, if the runner has one. Only logged when it
            differs from the conversation's; a turn can always be finished.
        stop_reason: Why a failed turn stopped.
        result_subtype: Subtype of the SDK's result message.
        usage: Token usage reported by the SDK.

    Returns:
        The turn, ``completed`` or ``stopping``.

    Raises:
        ValueError: If ``status`` is not a finished status.
        InvalidSessionIdError: If ``session_id`` is not a UUID.
        InvalidTurnTokenError: If the turn doesn't exist or the token isn't its.
        TurnNotActiveError: If the turn isn't ``running``.
    """
    if status not in FINISHED_TURN_STATUSES:
        raise ValueError(f"A turn can't be completed as {status!r}.")
    if session_id is not None:
        session_id = _parse_session_id(session_id)
    turn, conversation = await _lock_running_turn(session, turn_id=turn_id, token=token)
    stored_session_id = conversation.session_id
    if None not in (session_id, stored_session_id) and session_id != stored_session_id:
        logger.warning(
            "Turn %s reported session %s; conversation %s has %s",
            turn_id,
            session_id,
            conversation.id,
            stored_session_id,
        )

    if status == TurnStatus.COMPLETED:
        turn.status = TurnStatus.COMPLETED
        turn.finished_at = func.now()
    else:
        turn.status = TurnStatus.STOPPING
    turn.stop_reason = stop_reason
    turn.result_subtype = result_subtype
    turn.usage = usage
    turn.check_at = func.now()
    await _commit_turn(session, turn)
    logger.info("Turn %s reported %s (stop_reason=%s)", turn_id, status, stop_reason)
    return turn


async def stop_turn(
    session: AsyncSession, *, turn_id: uuid.UUID, stop_reason: TurnStopReason
) -> Turn | None:
    """Stop a ``starting`` or ``running`` turn on the API's side.

    For when the runner can't report (the launch failed, the runner is lost, the
    turn ran past its deadline) or the user cancels. Needs no token. From then on
    every runner call gets ``TurnNotActiveError``, except saves of entries
    (``ingest_entries``), taken until the turn has finished.

    - ``starting``: the agent hasn't done anything (its runner hasn't checked
      in), so the turn is ``failed`` at once and the conversation is free.
    - ``running``: a tool the agent started may still be running, so the turn is
      ``stopping`` until the recovery loop has deleted its sandbox; then it is
      ``failed``.

    Either way the recovery loop is due to look at the turn at once, and deletes
    its sandbox. Takes the same locks as ``complete_turn`` and
    ``set_turn_running`` (conversation, then turn), so it can't overwrite a
    result the runner reports, or miss a check-in, at the same moment: whichever
    commits first wins.

    Args:
        session: Session to write with. It is committed when the turn changes.
        turn_id: Id of the turn.
        stop_reason: Why it stops.

    Returns:
        The turn, ``failed`` or ``stopping``; None if it was already stopping or
        finished (nothing changed).

    Raises:
        TurnNotFoundError: If no turn has this id.
    """
    turn = await _lock_turn(session, turn_id=turn_id)
    if turn.status == TurnStatus.STARTING:
        turn.status = TurnStatus.FAILED
        turn.finished_at = func.now()
    elif turn.status == TurnStatus.RUNNING:
        turn.status = TurnStatus.STOPPING
    else:
        return None
    turn.stop_reason = stop_reason
    turn.check_at = func.now()
    await _commit_turn(session, turn)
    logger.info("Turn %s is %s (stop_reason=%s)", turn_id, turn.status, stop_reason)
    return turn


async def finish_stopped_turn(
    session: AsyncSession, *, turn_id: uuid.UUID
) -> Turn | None:
    """Make a ``stopping`` turn ``failed``, once its sandbox is confirmed gone.

    Only the recovery loop calls this. The recovery loop is due to look at the
    turn once more, to announce the end and confirm no sandbox is left.

    Args:
        session: Session to write with. It is committed when the turn changes.
        turn_id: Id of the turn.

    Returns:
        The failed turn, or None if it wasn't ``stopping`` (nothing changed).

    Raises:
        TurnNotFoundError: If no turn has this id.
    """
    turn = await _lock_turn(session, turn_id=turn_id)
    if turn.status != TurnStatus.STOPPING:
        return None
    turn.status = TurnStatus.FAILED
    turn.finished_at = func.now()
    turn.check_at = func.now()
    await _commit_turn(session, turn)
    logger.info("Turn %s failed (stop_reason=%s)", turn_id, turn.stop_reason)
    return turn


async def list_messages(
    session: AsyncSession,
    *,
    conversation_id: uuid.UUID,
    user_id: uuid.UUID,
    after_seq: int = 0,
    limit: int = 500,
) -> list[Message]:
    """List the entries of a conversation the chat UI shows, oldest first.

    This is the full history: entries before a compaction boundary are included,
    with the boundary and its summary marking where the agent's context was
    compacted. Entries stored in Blob are listed without their data.

    Args:
        session: Session to read with.
        conversation_id: Id of the conversation.
        user_id: Id of the user who must own it.
        after_seq: Return entries after this ``seq``; 0 starts at the beginning.
        limit: Maximum number of entries to return.

    Returns:
        Up to ``limit`` messages in ``seq`` order.

    Raises:
        ConversationNotFoundError: If the conversation isn't the user's or its
            workspace is gone.
    """
    conversation = await get_conversation(
        session, conversation_id=conversation_id, user_id=user_id
    )
    rows = await session.execute(
        select(SessionEntry, Turn.status)
        .join(Turn, Turn.id == SessionEntry.turn_id)
        .where(
            SessionEntry.conversation_id == conversation.id,
            SessionEntry.kind.in_(MESSAGE_KINDS),
            SessionEntry.seq > after_seq,
        )
        .order_by(SessionEntry.seq)
        .limit(limit)
    )
    return [
        Message(
            seq=row.seq,
            kind=row.kind,
            turn_id=row.turn_id,
            turn_status=turn_status,
            created_at=row.created_at,
            data=row.data,
            payload_omitted=row.payload_ref is not None,
        )
        for row, turn_status in rows
    ]


async def _lock_running_turn(
    session: AsyncSession, *, turn_id: uuid.UUID, token: str
) -> tuple[Turn, Conversation]:
    turn, conversation = await _lock_turn_with_token(
        session, turn_id=turn_id, token=token
    )
    if turn.status != TurnStatus.RUNNING:
        raise TurnNotActiveError(f"Turn {turn_id} is not running.")
    return turn, conversation


async def _lock_turn_with_token(
    session: AsyncSession, *, turn_id: uuid.UUID, token: str
) -> tuple[Turn, Conversation]:
    # Token first, so a caller without it learns nothing about the turn.
    turn = await session.get(Turn, turn_id)
    if turn is None or not token_matches(token, turn.token_hash):
        raise InvalidTurnTokenError(f"Not allowed to write to turn {turn_id}.")
    # Always conversation, then turn: check-ins, ingests, completes and stops of
    # one conversation queue here, so none can land after the turn has finished.
    conversation = await session.get(
        Conversation,
        turn.conversation_id,
        with_for_update=True,
        populate_existing=True,
    )
    if conversation is None:
        raise InvalidTurnTokenError(f"Not allowed to write to turn {turn_id}.")
    turn = await session.get(Turn, turn_id, populate_existing=True)
    if turn is None:
        raise TurnNotActiveError(f"Turn {turn_id} is not running.")
    return turn, conversation


async def _put_payloads(
    session: AsyncSession,
    payloads: TranscriptBlobStore,
    *,
    turn_id: uuid.UUID,
    token: str,
    blobs: Mapping[str, bytes],
) -> None:
    # Before the row lock, and with the read transaction ended, so no connection
    # is held during the uploads. The token is checked first: only the turn's
    # runner may write its conversation's paths. Entries already saved aren't
    # uploaded again (a resend); the check under the lock still decides what is
    # stored. The paths are deterministic, so an entry uploaded twice by
    # concurrent batches, or left by a failed commit, is harmless.
    turn = await session.get(Turn, turn_id)
    if turn is None or not token_matches(token, turn.token_hash):
        raise InvalidTurnTokenError(f"Not allowed to write to turn {turn_id}.")
    conversation_id = turn.conversation_id
    saved = set(
        await session.scalars(
            select(SessionEntry.entry_key).where(
                SessionEntry.conversation_id == conversation_id,
                SessionEntry.entry_key.in_(blobs),
            )
        )
    )
    await session.commit()
    for key, data in blobs.items():
        if key not in saved:
            await payloads.put(payload_path(conversation_id, key), data)


async def _lock_turn(session: AsyncSession, *, turn_id: uuid.UUID) -> Turn:
    turn = await session.get(Turn, turn_id)
    if turn is None:
        raise TurnNotFoundError(f"Turn {turn_id} not found.")
    # Conversation, then turn, like _lock_running_turn.
    await session.get(
        Conversation,
        turn.conversation_id,
        with_for_update=True,
        populate_existing=True,
    )
    turn = await session.get(Turn, turn_id, populate_existing=True)
    if turn is None:
        raise TurnNotFoundError(f"Turn {turn_id} not found.")
    return turn


async def _commit_turn(session: AsyncSession, turn: Turn) -> None:
    # Load the server-set times before committing, in the same transaction, so
    # callers don't trigger IO reading them: a refresh after the commit would
    # check a connection out again and leave a transaction open until the session
    # closes.
    await session.flush()
    await session.refresh(turn)
    await session.commit()


def _claim_session_id(conversation: Conversation, session_id: str) -> None:
    if conversation.session_id is None:
        conversation.session_id = session_id
    elif conversation.session_id != session_id:
        raise SessionMismatchError(
            f"Conversation {conversation.id} belongs to another session."
        )


def _parse_session_id(session_id: str) -> str:
    try:
        return str(uuid.UUID(session_id))
    except ValueError as exc:
        raise InvalidSessionIdError(
            f"Session id {session_id!r} is not a UUID."
        ) from exc


async def _stream_entries(
    db: DatabaseSessionManager,
    payloads: TranscriptBlobStore,
    *,
    conversation_id: uuid.UUID,
) -> AsyncIterator[dict[str, Any]]:
    # Entries are only ever appended, so paging by seq misses and repeats nothing.
    after_seq = 0
    while True:
        async with db.session() as session:
            rows = (
                await session.scalars(
                    select(SessionEntry)
                    .where(
                        SessionEntry.conversation_id == conversation_id,
                        SessionEntry.seq > after_seq,
                    )
                    .order_by(SessionEntry.seq)
                    .limit(_LOAD_BATCH_SIZE)
                )
            ).all()
            # Read before the session closes: its rollback expires the rows.
            page = [(row.seq, row.payload_ref, row.data) for row in rows]
        # Yielded after the session has closed: the runner reads at its own pace.
        for _, payload_ref, data in page:
            # A check constraint guarantees exactly one of the two is set.
            if payload_ref is not None:
                yield json.loads(await payloads.get(payload_ref))
            elif data is not None:
                yield data
        if len(page) < _LOAD_BATCH_SIZE:
            return
        after_seq = page[-1][0]

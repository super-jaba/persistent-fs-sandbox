import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field

import pytest
from sqlalchemy import event, select

from core.conversations import (
    InvalidTurnTokenError,
    TurnInProgressError,
    TurnNotActiveError,
    complete_turn,
    finish_stopped_turn,
    ingest_entries,
    list_messages,
    load_entries,
    set_turn_launched,
    set_turn_running,
    start_turn,
    stop_turn,
)
from core.conversations.actions import (
    _LOAD_BATCH_SIZE,
    CHECK_IN_S,
    FIRST_CHECK_S,
    HARD_GRACE_S,
    LAUNCH_BUDGET_S,
)
from core.conversations.entries import INLINE_PAYLOAD_LIMIT
from core.infra.database.tables import (
    Conversation,
    EntryKind,
    SessionEntry,
    TurnStatus,
    TurnStopReason,
)


@dataclass
class _DbCalls:
    """What a block did with the database."""

    checkouts: int = 0
    statements: list[str] = field(default_factory=list)


@contextmanager
def _db_calls(world) -> Iterator[_DbCalls]:
    """Count the pool checkouts and statements made inside the block."""
    engine = world.db.engine.sync_engine
    calls = _DbCalls()

    def on_checkout(*_):
        calls.checkouts += 1

    def on_execute(conn, cursor, statement, *_):
        calls.statements.append(statement)

    event.listen(engine, "checkout", on_checkout)
    event.listen(engine, "before_cursor_execute", on_execute)
    try:
        yield calls
    finally:
        event.remove(engine, "checkout", on_checkout)
        event.remove(engine, "before_cursor_execute", on_execute)


class _Payloads:
    """Stands in for ``TranscriptBlobStore``."""

    def __init__(self) -> None:
        self.blobs: dict[str, bytes] = {}

    async def put(self, path: str, data: bytes) -> None:
        self.blobs[path] = data

    async def get(self, path: str) -> bytes:
        return self.blobs[path]


async def _started(world):
    """A turn just started, in a conversation of its own."""
    seed = await world.make_turn(TurnStatus.COMPLETED, check_in_s=None)
    async with world.db.session() as session:
        conversation = await session.get(Conversation, seed.conversation_id)
        turn = await start_turn(
            session,
            conversation_id=seed.conversation_id,
            user_id=conversation.owner_id,
            prompt="Do it",
        )
        session.expunge(turn)
    world.turn_ids.append(turn.id)
    return turn


async def _launched(world):
    """A turn launched in a sandbox, still starting, with its runner's token."""
    turn = await _started(world)
    async with world.db.session() as session:
        turn, token = await set_turn_launched(
            session, turn_id=turn.id, sandbox_id="sbx-1"
        )
        session.expunge(turn)
    return turn, token


async def _check_in(world, turn_id, token):
    async with world.db.session() as session:
        turn = await set_turn_running(
            session, turn_id=turn_id, token=token, timeout_s=1800
        )
        session.expunge(turn)
    return turn


async def _running(world):
    """A turn whose runner has checked in, with the runner's token."""
    turn, token = await _launched(world)
    return await _check_in(world, turn.id, token), token


async def _start_another(world, conversation_id):
    async with world.db.session() as session:
        conversation = await session.get(Conversation, conversation_id)
        turn = await start_turn(
            session,
            conversation_id=conversation_id,
            user_id=conversation.owner_id,
            prompt="Next",
        )
        session.expunge(turn)
    world.turn_ids.append(turn.id)
    return turn


def test_transitions_schedule_the_recovery_loop(run):
    async def body(world):
        started = await _started(world)
        budget = (started.deadline_at - started.started_at).total_seconds()
        async with world.db.session() as session:
            launched, token = await set_turn_launched(
                session, turn_id=started.id, sandbox_id="sbx-1"
            )
            session.expunge(launched)
        check_in_window = await world.check_in_s(started.id)
        running = await _check_in(world, started.id, token)

        # Due at once: a recovery loop launches it.
        assert started.check_at == started.started_at
        assert budget == pytest.approx(LAUNCH_BUDGET_S, abs=1)
        assert launched.status == TurnStatus.STARTING
        assert launched.check_at == launched.deadline_at
        assert check_in_window == pytest.approx(CHECK_IN_S, abs=2)
        assert running.status == TurnStatus.RUNNING
        assert (running.check_at - running.updated_at).total_seconds() == (
            pytest.approx(FIRST_CHECK_S, abs=1)
        )
        assert (running.deadline_at - running.updated_at).total_seconds() == (
            pytest.approx(1800 + HARD_GRACE_S, abs=1)
        )

    run(body)


def test_a_turn_stopped_before_its_runner_checks_in_fails_at_once(run):
    async def body(world):
        turn, token = await _launched(world)

        async with world.db.session() as session:
            stopped = await stop_turn(
                session, turn_id=turn.id, stop_reason=TurnStopReason.CANCELLED
            )
            session.expunge(stopped)
        # No agent can have run: the conversation takes a new message at once.
        await _start_another(world, turn.conversation_id)
        with pytest.raises(TurnNotActiveError):
            await _check_in(world, turn.id, token)

        assert stopped is not None and stopped.status == TurnStatus.FAILED
        assert stopped.stop_reason == TurnStopReason.CANCELLED
        assert stopped.finished_at is not None
        # Due at once, so the loop announces the end and deletes the sandbox.
        assert (await world.check_in_s(turn.id) or 1) <= 0

    run(body)


def test_a_check_in_needs_the_token_and_can_be_repeated(run):
    async def body(world):
        turn, token = await _launched(world)

        with pytest.raises(InvalidTurnTokenError):
            await _check_in(world, turn.id, "not-the-token")
        first = await _check_in(world, turn.id, token)
        again = await _check_in(world, turn.id, token)

        assert first.status == again.status == TurnStatus.RUNNING
        # A repeat changes nothing, so it can't push the deadline out.
        assert again.deadline_at == first.deadline_at

    run(body)


def test_a_runner_can_only_save_once_it_has_checked_in(run):
    async def body(world):
        turn, token = await _launched(world)

        async with world.db.session() as session:
            with pytest.raises(TurnNotActiveError):
                await complete_turn(
                    session, turn_id=turn.id, token=token, status=TurnStatus.COMPLETED
                )

    run(body)


def test_a_stopping_turn_keeps_the_conversation_locked(run):
    async def body(world):
        turn, _ = await _running(world)
        async with world.db.session() as session:
            await stop_turn(session, turn_id=turn.id, stop_reason=TurnStopReason.LOST)
        async with world.db.session() as session:
            conversation = await session.get(Conversation, turn.conversation_id)
            with pytest.raises(TurnInProgressError):
                await start_turn(
                    session,
                    conversation_id=turn.conversation_id,
                    user_id=conversation.owner_id,
                    prompt="Next",
                )

    run(body)


def test_runner_reporting_failed_leaves_the_turn_stopping(run):
    async def body(world):
        turn, token = await _running(world)

        async with world.db.session() as session:
            reported = await complete_turn(
                session,
                turn_id=turn.id,
                token=token,
                status=TurnStatus.FAILED,
                stop_reason=TurnStopReason.LOG_UNAVAILABLE,
                result_subtype="error_during_execution",
            )
            session.expunge(reported)

        assert reported.status == TurnStatus.STOPPING
        assert reported.stop_reason == TurnStopReason.LOG_UNAVAILABLE
        assert reported.result_subtype == "error_during_execution"
        assert reported.finished_at is None
        assert (await world.check_in_s(turn.id) or 1) <= 0

    run(body)


def test_runner_reporting_completed_finishes_the_turn(run):
    async def body(world):
        turn, token = await _running(world)

        async with world.db.session() as session:
            reported = await complete_turn(
                session, turn_id=turn.id, token=token, status=TurnStatus.COMPLETED
            )
            session.expunge(reported)

        assert reported.status == TurnStatus.COMPLETED
        assert reported.finished_at is not None
        assert (await world.check_in_s(turn.id) or 1) <= 0

    run(body)


def test_stop_then_finish(run):
    async def body(world):
        turn, token = await _running(world)

        async with world.db.session() as session:
            stopped = await stop_turn(
                session, turn_id=turn.id, stop_reason=TurnStopReason.CANCELLED
            )
            session.expunge(stopped)
        async with world.db.session() as session:
            repeated = await stop_turn(
                session, turn_id=turn.id, stop_reason=TurnStopReason.LOST
            )
        async with world.db.session() as session:
            with pytest.raises(TurnNotActiveError):
                await complete_turn(
                    session, turn_id=turn.id, token=token, status=TurnStatus.COMPLETED
                )
        async with world.db.session() as session:
            failed = await finish_stopped_turn(session, turn_id=turn.id)
            session.expunge(failed)
        async with world.db.session() as session:
            again = await finish_stopped_turn(session, turn_id=turn.id)

        assert stopped is not None and stopped.status == TurnStatus.STOPPING
        assert repeated is None
        assert failed is not None and failed.status == TurnStatus.FAILED
        assert failed.stop_reason == TurnStopReason.CANCELLED
        assert failed.finished_at is not None
        assert again is None
        # Due again, so the loop announces the end and confirms the sandbox is gone.
        assert (await world.check_in_s(turn.id) or 1) <= 0

    run(body)


def test_finish_leaves_a_turn_that_isnt_stopping(run):
    async def body(world):
        turn, _ = await _running(world)

        async with world.db.session() as session:
            assert await finish_stopped_turn(session, turn_id=turn.id) is None

        assert (await world.get_turn(turn.id)).status == TurnStatus.RUNNING

    run(body)


def test_messages_carry_their_turns_status(run):
    async def body(world):
        failed = await world.make_turn(TurnStatus.FAILED)
        async with world.db.session() as session:
            conversation = await session.get(Conversation, failed.conversation_id)
            session.add(
                SessionEntry(
                    conversation_id=failed.conversation_id,
                    turn_id=failed.id,
                    seq=1,
                    entry_key="k1",
                    kind=EntryKind.ASSISTANT,
                    data={"type": "assistant"},
                )
            )
            await session.commit()
            owner_id = conversation.owner_id

        async with world.db.session() as session:
            messages = await list_messages(
                session, conversation_id=failed.conversation_id, user_id=owner_id
            )

        assert [message.turn_status for message in messages] == [TurnStatus.FAILED]

    run(body)


def test_turn_changes_check_out_one_connection(run):
    async def body(world):
        turn, token = await _launched(world)

        with _db_calls(world) as check_in:
            await _check_in(world, turn.id, token)
        with _db_calls(world) as complete:
            async with world.db.session() as session:
                await complete_turn(
                    session, turn_id=turn.id, token=token, status=TurnStatus.FAILED
                )
        with _db_calls(world) as finish:
            async with world.db.session() as session:
                await finish_stopped_turn(session, turn_id=turn.id)
        other, _ = await _running(world)
        with _db_calls(world) as stop:
            async with world.db.session() as session:
                stopped = await stop_turn(
                    session, turn_id=other.id, stop_reason=TurnStopReason.CANCELLED
                )

        # The server-set times are loaded before the commit, not after it.
        assert [check_in.checkouts, complete.checkouts, finish.checkouts] == [1, 1, 1]
        assert stop.checkouts == 1
        assert stopped is not None and stopped.updated_at is not None

    run(body)


def test_saving_entries_doesnt_write_the_turn(run):
    async def body(world):
        turn, token = await _running(world)
        entries = [{"uuid": str(uuid.uuid4()), "type": "user"} for _ in range(3)]

        with _db_calls(world) as calls:
            async with world.db.session() as session:
                stored = await ingest_entries(
                    session,
                    _Payloads(),
                    turn_id=turn.id,
                    token=token,
                    session_id=str(uuid.uuid4()),
                    entries=entries,
                )

        assert stored == 3
        assert calls.checkouts == 1
        assert not [s for s in calls.statements if s.startswith("UPDATE turns")]

    run(body)


def test_a_resumed_session_streams_every_entry_in_order(run):
    async def body(world):
        turn, token = await _running(world)
        session_id = str(uuid.uuid4())
        payloads = _Payloads()
        large = "x" * (INLINE_PAYLOAD_LIMIT + 1)
        # A whole number of pages, so the last page read is empty.
        entries = [
            {
                "uuid": str(uuid.uuid4()),
                "type": "user",
                "n": n,
                **({"message": {"content": large}} if n % 70 == 0 else {}),
            }
            for n in range(2 * _LOAD_BATCH_SIZE)
        ]
        async with world.db.session() as session:
            await ingest_entries(
                session,
                payloads,
                turn_id=turn.id,
                token=token,
                session_id=session_id,
                entries=entries,
            )

        async with world.db.session() as session:
            stream = await load_entries(
                session, world.db, payloads, session_id=session_id, token=token
            )
        # The checks' session is closed: each page opens one of its own.
        with _db_calls(world) as calls:
            loaded = [entry async for entry in stream]

        assert payloads.blobs
        assert [entry["n"] for entry in loaded] == list(range(2 * _LOAD_BATCH_SIZE))
        assert loaded == entries
        assert calls.checkouts == 3

    run(body)


def test_large_entries_are_uploaded_with_no_connection_held(run):
    async def body(world):
        turn, token = await _running(world)
        session_id = str(uuid.uuid4())
        pool = world.db.engine.pool
        held: list[int] = []

        class Payloads(_Payloads):
            async def put(self, path: str, data: bytes) -> None:
                held.append(pool.checkedout())
                await super().put(path, data)

        payloads = Payloads()
        large = "x" * (INLINE_PAYLOAD_LIMIT + 1)
        entries = [
            {"uuid": str(uuid.uuid4()), "type": "user", "message": {"content": large}},
            {"uuid": str(uuid.uuid4()), "type": "user"},
        ]

        async def save(token=token):
            async with world.db.session() as session:
                return await ingest_entries(
                    session,
                    payloads,
                    turn_id=turn.id,
                    token=token,
                    session_id=session_id,
                    entries=entries,
                )

        with pytest.raises(InvalidTurnTokenError):
            await save(token="wrong")
        assert payloads.blobs == {}

        assert await save() == 2
        assert await save() == 0  # a resend stores nothing twice
        assert held == [0]  # nor uploads it again
        async with world.db.session() as session:
            rows = (
                await session.scalars(
                    select(SessionEntry)
                    .where(SessionEntry.conversation_id == turn.conversation_id)
                    .order_by(SessionEntry.seq)
                )
            ).all()
            assert [row.seq for row in rows] == [1, 2]
            assert rows[0].payload_ref in payloads.blobs and rows[0].data is None
            assert rows[1].payload_ref is None and rows[1].data == entries[1]

    run(body)


def test_a_save_under_way_when_the_turn_is_stopped_is_kept(run):
    async def body(world):
        turn, token = await _running(world)
        session_id = str(uuid.uuid4())

        class Payloads(_Payloads):
            async def put(self, path: str, data: bytes) -> None:
                # The user stops the turn while the large entry uploads.
                async with world.db.session() as session:
                    await stop_turn(
                        session, turn_id=turn.id, stop_reason=TurnStopReason.CANCELLED
                    )
                await super().put(path, data)

        async def save(payloads, entry):
            async with world.db.session() as session:
                return await ingest_entries(
                    session,
                    payloads,
                    turn_id=turn.id,
                    token=token,
                    session_id=session_id,
                    entries=[entry],
                )

        large = "x" * (INLINE_PAYLOAD_LIMIT + 1)
        entry = {
            "uuid": str(uuid.uuid4()),
            "type": "user",
            "message": {"content": large},
        }

        assert await save(Payloads(), entry) == 1
        assert (await world.get_turn(turn.id)).status == TurnStatus.STOPPING

        # Its sandbox is gone and it has finished: saves are refused from now on.
        async with world.db.session() as session:
            await finish_stopped_turn(session, turn_id=turn.id)
        with pytest.raises(TurnNotActiveError):
            await save(_Payloads(), {"uuid": str(uuid.uuid4()), "type": "user"})

    run(body)

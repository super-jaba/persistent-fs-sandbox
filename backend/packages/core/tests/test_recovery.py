import asyncio

import pytest
from sqlalchemy import text

from core.conversations import check_turn, recovery, run_recovery
from core.conversations.recovery import (
    DELETE_RECHECK_S,
    LEASE_S,
    RECHECK_S,
    SILENT_ALIVE_MAX_S,
    probe_runner,
)
from core.conversations.schedule import claim_due_turns
from core.infra.database.tables import TurnStatus, TurnStopReason


async def _claim_one(world):
    async with world.db.session() as session:
        (due,) = await claim_due_turns(session, limit=10, claim_s=120)
    return due


async def _check(world, *, in_grace=False):
    due = await _claim_one(world)
    await check_turn(world.db, world.infra, world.redis, due, in_grace=in_grace)
    return due


def test_a_fresh_heartbeat_reschedules_without_probing(run):
    async def body(world):
        turn = await world.make_turn()
        world.sandboxes.add(turn.id)
        await world.set_heartbeat(turn.id, age_s=20)

        await _check(world)

        assert (await world.get_turn(turn.id)).status == TurnStatus.RUNNING
        assert world.sandboxes.execs == 0
        assert await world.check_in_s(turn.id) == pytest.approx(LEASE_S - 20, abs=2)

    run(body)


def test_a_dead_runner_is_stopped_as_lost(run):
    async def body(world):
        turn = await world.make_turn()
        world.sandboxes.add(turn.id, alive=False)
        await world.set_heartbeat(turn.id, age_s=LEASE_S + 5)

        await _check(world)

        stopped = await world.get_turn(turn.id)
        assert stopped.status == TurnStatus.STOPPING
        assert stopped.stop_reason == TurnStopReason.LOST
        assert await world.stream_statuses(turn.id) == ["stopping"]
        assert (await world.check_in_s(turn.id) or 1) <= 0

    run(body)


def test_a_turn_without_a_running_sandbox_is_lost(run):
    async def body(world):
        turn = await world.make_turn()

        await _check(world)

        assert (await world.get_turn(turn.id)).stop_reason == TurnStopReason.LOST

    run(body)


@pytest.mark.parametrize(
    ("age_s", "in_grace", "lost"),
    [
        (LEASE_S + 5, False, False),
        (SILENT_ALIVE_MAX_S + 5, False, True),
        (SILENT_ALIVE_MAX_S + 5, True, False),
        (None, False, False),
    ],
    ids=["silent-briefly", "silent-for-long", "startup-grace", "no-heartbeat"],
)
def test_an_alive_runner_is_stopped_only_when_silent_for_long(
    run, age_s, in_grace, lost
):
    async def body(world):
        turn = await world.make_turn()
        world.sandboxes.add(turn.id, alive=True)
        if age_s is not None:
            await world.set_heartbeat(turn.id, age_s=age_s)

        await _check(world, in_grace=in_grace)

        status = (await world.get_turn(turn.id)).status
        if lost:
            assert status == TurnStatus.STOPPING
        else:
            assert status == TurnStatus.RUNNING
            assert await world.check_in_s(turn.id) == pytest.approx(RECHECK_S, abs=2)

    run(body)


def test_azure_errors_never_stop_a_turn(run):
    async def body(world):
        turn = await world.make_turn()
        world.sandboxes.add(turn.id)
        world.sandboxes.failing = True

        assert await probe_runner(world.infra, turn_id=turn.id) == "unknown"
        await _check(world)

        assert (await world.get_turn(turn.id)).status == TurnStatus.RUNNING
        assert await world.check_in_s(turn.id) == pytest.approx(RECHECK_S, abs=2)

    run(body)


def test_a_turn_past_its_deadline_is_stopped(run):
    async def body(world):
        running = await world.make_turn(deadline_in_s=-1)
        await world.set_heartbeat(running.id, age_s=1)
        starting = await world.make_turn(TurnStatus.STARTING, deadline_in_s=-1)

        async with world.db.session() as session:
            claimed = await claim_due_turns(session, limit=10, claim_s=120)
        for due in claimed:
            await check_turn(world.db, world.infra, world.redis, due)

        timed_out = await world.get_turn(running.id)
        never_ran = await world.get_turn(starting.id)
        assert (timed_out.status, timed_out.stop_reason) == (
            TurnStatus.STOPPING,
            TurnStopReason.TIMEOUT,
        )
        # No agent ran in a turn still starting: it is over at once.
        assert (never_ran.status, never_ran.stop_reason) == (
            TurnStatus.FAILED,
            TurnStopReason.ERROR,
        )

    run(body)


def test_a_runner_that_never_checks_in_has_its_turn_failed_and_sandbox_deleted(run):
    async def body(world):
        turn = await world.make_turn(TurnStatus.STARTING, deadline_in_s=-1)
        sandbox_id = world.sandboxes.add(turn.id)

        await _check(world)
        failed = await world.get_turn(turn.id)
        await _check(world)

        assert failed.status == TurnStatus.FAILED
        assert failed.finished_at is not None
        assert world.sandboxes.deletes == [sandbox_id]
        assert await world.stream_statuses(turn.id) == ["failed"]

    run(body)


def test_a_starting_turn_is_looked_at_again_by_its_deadline(run):
    async def body(world):
        turn = await world.make_turn(TurnStatus.STARTING, deadline_in_s=300)

        await _check(world)

        assert (await world.get_turn(turn.id)).status == TurnStatus.STARTING
        assert await world.check_in_s(turn.id) == pytest.approx(300, abs=2)

    run(body)


def test_a_reschedule_never_passes_the_deadline(run):
    async def body(world):
        turn = await world.make_turn(deadline_in_s=10)
        await world.set_heartbeat(turn.id, age_s=1)

        await _check(world)

        assert await world.check_in_s(turn.id) == pytest.approx(10, abs=2)

    run(body)


def test_a_stopping_turn_fails_only_once_its_sandbox_is_gone(run):
    async def body(world):
        turn = await world.make_turn(TurnStatus.STOPPING)
        sandbox_id = world.sandboxes.add(turn.id)
        await world.redis.set(f"turn:{turn.id}:auth", "hash")

        await _check(world)
        deleting = await world.get_turn(turn.id)
        wait_s = await world.check_in_s(turn.id)
        world.sandboxes.finish_deletes()
        await _set_due(world, turn.id)
        await _check(world)
        failed = await world.get_turn(turn.id)
        await _check(world)  # failed: announces again, confirms, clears

        assert deleting.status == TurnStatus.STOPPING
        assert world.sandboxes.deletes == [sandbox_id]
        assert wait_s == pytest.approx(DELETE_RECHECK_S, abs=2)
        assert await world.redis.get(f"turn:{turn.id}:auth") is None
        assert failed.status == TurnStatus.FAILED
        assert await world.check_in_s(turn.id) is None
        assert await world.stream_statuses(turn.id) == ["failed"]

    run(body)


def test_a_completed_turns_sandbox_is_deleted_then_the_turn_cleared(run):
    async def body(world):
        turn = await world.make_turn(TurnStatus.COMPLETED)
        world.sandboxes.add(turn.id)

        await _check(world)
        assert await world.check_in_s(turn.id) == pytest.approx(DELETE_RECHECK_S, abs=2)
        world.sandboxes.finish_deletes()
        await _set_due(world, turn.id)
        await _check(world)

        assert (await world.get_turn(turn.id)).status == TurnStatus.COMPLETED
        assert await world.check_in_s(turn.id) is None
        assert await world.stream_statuses(turn.id) == ["completed"]

    run(body)


def test_checking_a_stopping_turn_twice_at_once_fails_it_once(run):
    async def body(world):
        turn = await world.make_turn(TurnStatus.STOPPING)
        due = await _claim_one(world)

        await asyncio.gather(
            check_turn(world.db, world.infra, world.redis, due),
            check_turn(world.db, world.infra, world.redis, due),
        )
        await check_turn(world.db, world.infra, world.redis, due)

        assert (await world.get_turn(turn.id)).status == TurnStatus.FAILED
        assert await world.stream_statuses(turn.id) == ["failed"]

    run(body)


def test_a_stopping_turn_waits_while_azure_is_unreachable(run):
    async def body(world):
        turn = await world.make_turn(TurnStatus.STOPPING)
        world.sandboxes.failing = True
        due = await _claim_one(world)

        with pytest.raises(RuntimeError):
            await check_turn(world.db, world.infra, world.redis, due)

        assert (await world.get_turn(turn.id)).status == TurnStatus.STOPPING

    run(body)


async def _set_due(world, turn_id):
    async with world.db.session() as session:
        await session.execute(
            text("UPDATE turns SET check_at = now() WHERE id = :id"), {"id": turn_id}
        )
        await session.commit()


def test_the_loop_finishes_a_stopping_turn_and_its_cleanup(run, monkeypatch):
    for name in ("POLL_S", "DELETE_RECHECK_S", "MIN_RECHECK_S"):
        monkeypatch.setattr(recovery, name, 0.1)

    async def body(world):
        stopping = await world.make_turn(TurnStatus.STOPPING)
        world.sandboxes.add(stopping.id)
        legacy = await world.make_turn(check_in_s=None, deadline_in_s=None)
        await world.set_heartbeat(legacy.id, age_s=1)

        loop = asyncio.create_task(run_recovery(world.db, world.infra, world.redis))
        try:
            for _ in range(100):
                world.sandboxes.finish_deletes()
                turn = await world.get_turn(stopping.id)
                if turn.status == TurnStatus.FAILED and turn.check_at is None:
                    break
                await asyncio.sleep(0.1)
        finally:
            loop.cancel()
            with pytest.raises(asyncio.CancelledError):
                await loop

        assert turn.status == TurnStatus.FAILED
        assert turn.check_at is None
        assert await world.stream_statuses(stopping.id) == ["failed"]
        # Queued at start, then rescheduled from its fresh heartbeat.
        adopted = await world.get_turn(legacy.id)
        assert adopted.status == TurnStatus.RUNNING
        assert adopted.deadline_at is not None
        assert (await world.check_in_s(legacy.id) or 0) > 30

    run(body)

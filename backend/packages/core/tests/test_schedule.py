import asyncio

from core.conversations.schedule import (
    claim_due_turns,
    clear_turn_check,
    release_turn_claims,
    reschedule_turn,
    schedule_unscheduled_turns,
)
from core.infra.database.tables import TurnStatus


def test_claim_takes_due_turns_once_until_the_claim_expires(run):
    async def body(world):
        due = await world.make_turn(check_in_s=-5, deadline_in_s=100)
        await world.make_turn(check_in_s=60)
        await world.make_turn(TurnStatus.COMPLETED, check_in_s=None)

        async with world.db.session() as session:
            claimed = await claim_due_turns(session, limit=10, claim_s=0.5)
        async with world.db.session() as session:
            again = await claim_due_turns(session, limit=10, claim_s=0.5)
        await asyncio.sleep(0.6)
        async with world.db.session() as session:
            expired = await claim_due_turns(session, limit=10, claim_s=0.5)

        assert [turn.id for turn in claimed] == [due.id]
        assert claimed[0].status == TurnStatus.RUNNING
        assert 95 < claimed[0].deadline_in_s <= 100
        assert not claimed[0].past_deadline
        assert again == []
        assert [turn.id for turn in expired] == [due.id]

    run(body)


def test_concurrent_claims_never_take_the_same_turn(run):
    async def body(world):
        turns = [await world.make_turn() for _ in range(20)]

        async def claim():
            async with world.db.session() as session:
                return await claim_due_turns(session, limit=7, claim_s=60)

        batches = await asyncio.gather(*(claim() for _ in range(4)))

        ids = [turn.id for batch in batches for turn in batch]
        assert len(ids) == len(set(ids))
        assert set(ids) == {turn.id for turn in turns}

    run(body)


def test_claim_reports_a_passed_deadline(run):
    async def body(world):
        await world.make_turn(TurnStatus.STARTING, deadline_in_s=-1, sandbox_id="s")

        async with world.db.session() as session:
            (claimed,) = await claim_due_turns(session, limit=10, claim_s=60)

        assert claimed.past_deadline

    run(body)


def test_reschedule_leaves_a_turn_whose_status_changed(run):
    async def body(world):
        turn = await world.make_turn(TurnStatus.STOPPING, check_in_s=-1)

        async with world.db.session() as session:
            await reschedule_turn(
                session, turn_id=turn.id, seen_status=TurnStatus.RUNNING, delay_s=300
            )
        unchanged = await world.check_in_s(turn.id)
        async with world.db.session() as session:
            await reschedule_turn(
                session, turn_id=turn.id, seen_status=TurnStatus.STOPPING, delay_s=300
            )

        assert unchanged is not None and unchanged < 0
        assert 295 < (await world.check_in_s(turn.id) or 0) <= 300

    run(body)


def test_clear_only_takes_finished_turns_off_the_queue(run):
    async def body(world):
        active = await world.make_turn(TurnStatus.STOPPING)
        finished = await world.make_turn(TurnStatus.FAILED)

        for turn in (active, finished):
            async with world.db.session() as session:
                await clear_turn_check(session, turn_id=turn.id)

        assert await world.check_in_s(active.id) is not None
        assert await world.check_in_s(finished.id) is None

    run(body)


def test_unscheduled_active_turns_are_queued_with_a_deadline(run):
    async def body(world):
        legacy = await world.make_turn(check_in_s=None, deadline_in_s=None)
        await world.make_turn(TurnStatus.COMPLETED, check_in_s=None)

        async with world.db.session() as session:
            queued = await schedule_unscheduled_turns(session)

        turn = await world.get_turn(legacy.id)
        assert queued == 1
        assert turn.check_at is not None
        assert turn.deadline_at is not None
        assert (turn.deadline_at - turn.started_at).total_seconds() == 3600

    run(body)


def test_launches_are_claimed_apart_from_other_turns(run):
    async def body(world):
        waiting = await world.make_turn(TurnStatus.STARTING)
        launched = await world.make_turn(TurnStatus.STARTING, sandbox_id="sbx-1")
        running = await world.make_turn()

        async with world.db.session() as session:
            launches = await claim_due_turns(
                session, limit=10, claim_s=60, launches=True
            )
        async with world.db.session() as session:
            others = await claim_due_turns(session, limit=10, claim_s=60)

        assert [turn.id for turn in launches] == [waiting.id]
        assert {turn.id for turn in others} == {launched.id, running.id}

    run(body)


def test_releasing_claims_makes_only_unlaunched_turns_due_again(run):
    async def body(world):
        waiting = await world.make_turn(TurnStatus.STARTING, check_in_s=300)
        launched = await world.make_turn(
            TurnStatus.STARTING, check_in_s=300, sandbox_id="sbx-1"
        )
        running = await world.make_turn(check_in_s=300)

        async with world.db.session() as session:
            await release_turn_claims(
                session, turn_ids=[waiting.id, launched.id, running.id]
            )

        assert await world.check_in_s(waiting.id) <= 0
        assert await world.check_in_s(launched.id) > 290
        assert await world.check_in_s(running.id) > 290

    run(body)

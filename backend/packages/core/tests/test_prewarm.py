import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import update

from core.conversations import (
    TurnLaunchConfig,
    check_prewarm,
    launch,
    launch_turn,
    recovery,
    request_prewarm,
    start_turn,
)
from core.conversations.actions import HARD_GRACE_S
from core.conversations.prewarm import (
    PREWARM_IDLE_S,
    PREWARM_MARGIN_S,
    claim_due_prewarms,
    set_prewarm_ready,
)
from core.infra.database.tables import PrewarmStatus, SandboxPrewarm, Workspace
from core.streams import ring_launch

CONFIG = TurnLaunchConfig(api_base_url="https://api.test", max_turns=1, timeout_s=60)


@pytest.fixture(autouse=True)
def _no_storage(monkeypatch):
    """Skip the workspace's Azure storage: the fake has no blobs or volumes."""

    async def ensure_workspace_storage(session, infra, *, workspace_id):
        workspace = await session.get(Workspace, workspace_id)
        await session.commit()
        return workspace

    monkeypatch.setattr(recovery, "ensure_workspace_storage", ensure_workspace_storage)
    monkeypatch.setattr(launch, "ensure_workspace_storage", ensure_workspace_storage)


async def _request(world, conversation):
    async with world.db.session() as session:
        return await request_prewarm(
            session, conversation_id=conversation.id, user_id=conversation.owner_id
        )


async def _get(world, prewarm_id) -> SandboxPrewarm:
    async with world.db.session() as session:
        prewarm = await session.get(SandboxPrewarm, prewarm_id)
        assert prewarm is not None
        session.expunge(prewarm)
        return prewarm


async def _handle_due(world, *, config=CONFIG):
    """Claim every due prewarm and handle it, as the recovery loop does."""
    async with world.db.session() as session:
        claimed = await claim_due_prewarms(session, limit=10, claim_s=60)
    for due in claimed:
        await check_prewarm(world.db, world.infra, due, launch=config)
    return claimed


async def _start(world, conversation):
    async with world.db.session() as session:
        return await start_turn(
            session,
            conversation_id=conversation.id,
            user_id=conversation.owner_id,
            prompt="Hello",
        )


async def _labels(world, conversation):
    async with world.db.session() as session:
        workspace = await session.get(Workspace, conversation.workspace_id)
        return workspace.sandbox_labels


async def _set(world, prewarm_id, **values):
    async with world.db.session() as session:
        await session.execute(
            update(SandboxPrewarm)
            .where(SandboxPrewarm.id == prewarm_id)
            .values(**values)
        )
        await session.commit()


def _sandbox_of(world, prewarm):
    (ref,) = [
        ref
        for ref in world.sandboxes.sandboxes.values()
        if ref.labels.get("turn") == prewarm.turn_id.hex
    ]
    return ref


def test_a_prewarm_is_one_at_a_time_and_never_during_a_turn(run):
    async def body(world):
        conversation = await world.make_conversation()

        first = await _request(world, conversation)
        second = await _request(world, conversation)

        assert first is not None
        assert first.status == PrewarmStatus.PENDING
        assert second is None

        busy = await world.make_conversation()
        await world.make_turn(conversation_id=busy.id)
        assert await _request(world, busy) is None

    run(body)


def test_a_pending_prewarm_becomes_ready_with_its_sandbox(run):
    async def body(world):
        conversation = await world.make_conversation()
        prewarm = await _request(world, conversation)

        await _handle_due(world)

        ready = await _get(world, prewarm.id)
        assert ready.status == PrewarmStatus.READY
        ref = _sandbox_of(world, ready)
        assert ready.sandbox_id == ref.id
        assert ref.labels == {
            **await _labels(world, conversation),
            "turn": prewarm.turn_id.hex,
        }
        # Adoptable until the idle limit; due then.
        assert ready.check_at == ready.expires_at
        assert ready.expires_at - ready.created_at == pytest.approx(
            timedelta(seconds=PREWARM_IDLE_S), abs=timedelta(seconds=5)
        )

    run(body)


def test_a_prewarm_expires_when_its_sandbox_cant_fit_a_turn(run):
    async def body(world):
        conversation = await world.make_conversation()
        prewarm = await _request(world, conversation)
        # Its sandbox lives just 30 s more than a whole turn needs.
        short = TurnLaunchConfig(
            api_base_url="https://api.test",
            max_turns=1,
            timeout_s=60,
            sandbox_lifetime_s=60 + HARD_GRACE_S + PREWARM_MARGIN_S + 30,
        )

        await _handle_due(world, config=short)

        ready = await _get(world, prewarm.id)
        ref = _sandbox_of(world, ready)
        assert ready.expires_at - ref.created_at == pytest.approx(
            timedelta(seconds=30), abs=timedelta(seconds=1)
        )

    run(body)


def test_a_prewarm_fails_and_touches_nothing_when_the_workspace_has_a_sandbox(run):
    async def body(world):
        conversation = await world.make_conversation()
        # E.g. a turn running from another tab.
        other = world.sandboxes.add(labels=await _labels(world, conversation))
        prewarm = await _request(world, conversation)

        await _handle_due(world)

        failed = await _get(world, prewarm.id)
        assert failed.status == PrewarmStatus.FAILED
        assert failed.check_at is None
        assert world.sandboxes.creates == []
        assert world.sandboxes.deletes == []
        assert list(world.sandboxes.sandboxes) == [other]

    run(body)


def test_a_prewarm_fails_when_a_turn_started_first(run):
    async def body(world):
        conversation = await world.make_conversation()
        prewarm = await _request(world, conversation)
        await world.make_turn(conversation_id=conversation.id)

        await _handle_due(world)

        assert (await _get(world, prewarm.id)).status == PrewarmStatus.FAILED
        assert world.sandboxes.creates == []

    run(body)


def test_an_unused_prewarm_has_its_own_sandbox_deleted(run):
    async def body(world):
        conversation = await world.make_conversation()
        prewarm = await _request(world, conversation)
        await _handle_due(world)
        own = (await _get(world, prewarm.id)).sandbox_id
        await _set(world, prewarm.id, check_at=datetime.now(UTC))

        await _handle_due(world)  # expired: releasing
        await _handle_due(world)  # deletes its sandbox
        assert (await _get(world, prewarm.id)).status == PrewarmStatus.RELEASING
        world.sandboxes.finish_deletes()
        await _set(world, prewarm.id, check_at=datetime.now(UTC))
        await _handle_due(world)

        released = await _get(world, prewarm.id)
        assert released.status == PrewarmStatus.RELEASED
        assert released.check_at is None
        assert world.sandboxes.deletes == [own]
        assert world.sandboxes.sandboxes == {}

    run(body)


def test_a_turn_adopts_a_ready_prewarm(run):
    async def body(world):
        conversation = await world.make_conversation()
        prewarm = await _request(world, conversation)
        await _handle_due(world)

        turn = await _start(world, conversation)

        assert turn.id == prewarm.turn_id
        adopted = await _get(world, prewarm.id)
        assert adopted.status == PrewarmStatus.ADOPTED
        assert adopted.check_at is None

    run(body)


def test_a_turn_adopts_a_prewarm_still_being_created(run):
    async def body(world):
        conversation = await world.make_conversation()
        prewarm = await _request(world, conversation)
        await _set(world, prewarm.id, status=PrewarmStatus.CREATING)

        turn = await _start(world, conversation)

        assert turn.id == prewarm.turn_id
        assert (await _get(world, prewarm.id)).status == PrewarmStatus.ADOPTED

    run(body)


def test_a_turn_releases_a_pending_prewarm_and_skips_an_expired_one(run):
    async def body(world):
        pending_conversation = await world.make_conversation()
        pending = await _request(world, pending_conversation)

        turn = await _start(world, pending_conversation)

        assert turn.id != pending.turn_id
        assert (await _get(world, pending.id)).status == PrewarmStatus.RELEASED

        expired_conversation = await world.make_conversation()
        expired = await _request(world, expired_conversation)
        await _handle_due(world)
        await _set(world, expired.id, expires_at=datetime.now(UTC))

        turn = await _start(world, expired_conversation)

        assert turn.id != expired.turn_id
        assert (await _get(world, expired.id)).status == PrewarmStatus.RELEASING

    run(body)


def test_a_launch_adopts_the_prewarmed_sandbox(run):
    async def body(world):
        conversation = await world.make_conversation()
        prewarm = await _request(world, conversation)
        await _handle_due(world)
        own = (await _get(world, prewarm.id)).sandbox_id
        turn = await _start(world, conversation)

        launched = await launch_turn(
            world.db, world.infra, world.redis, turn_id=turn.id, config=CONFIG
        )

        assert launched is not None
        assert launched.sandbox_id == own
        assert world.sandboxes.creates == [own]  # the prewarm's create only
        assert world.sandboxes.sandboxes[own].state == "Running"

    run(body)


def test_a_launch_replaces_a_prewarmed_sandbox_that_failed(run):
    async def body(world):
        conversation = await world.make_conversation()
        prewarm = await _request(world, conversation)
        await _handle_due(world)
        dead = (await _get(world, prewarm.id)).sandbox_id
        ref = world.sandboxes.sandboxes[dead]
        world.sandboxes.sandboxes[dead] = type(ref)(
            id=ref.id, state="Failed", labels=ref.labels, created_at=ref.created_at
        )
        turn = await _start(world, conversation)

        launched = await launch_turn(
            world.db, world.infra, world.redis, turn_id=turn.id, config=CONFIG
        )

        assert launched is not None
        assert launched.sandbox_id not in (None, dead)
        assert world.sandboxes.deletes == [dead]

    run(body)


def test_a_launch_waits_for_a_prewarm_being_created(run, monkeypatch):
    monkeypatch.setattr(launch, "PREWARM_POLL_S", 0.05)

    async def body(world):
        conversation = await world.make_conversation()
        prewarm = await _request(world, conversation)
        await _set(
            world,
            prewarm.id,
            status=PrewarmStatus.CREATING,
            check_at=datetime.now(UTC) + timedelta(seconds=60),
        )
        turn = await _start(world, conversation)

        task = asyncio.create_task(
            launch_turn(
                world.db, world.infra, world.redis, turn_id=turn.id, config=CONFIG
            )
        )
        await asyncio.sleep(0.3)
        assert not task.done()
        assert world.sandboxes.creates == []

        # The prewarm's create lands, then is recorded.
        own = world.sandboxes.add(
            labels={**await _labels(world, conversation), "turn": turn.id.hex},
            state="Creating",
            alive=False,
        )
        async with world.db.session() as session:
            status = await set_prewarm_ready(
                session,
                prewarm_id=prewarm.id,
                sandbox_id=own,
                usable_until=datetime.now(UTC) + timedelta(hours=1),
            )
        assert status == PrewarmStatus.ADOPTED

        launched = await asyncio.wait_for(task, 5)
        assert launched is not None
        assert launched.sandbox_id == own
        assert world.sandboxes.creates == []

    run(body)


def test_a_prewarm_given_up_while_created_deletes_its_sandbox(run, monkeypatch):
    async def body(world):
        conversation = await world.make_conversation()
        prewarm = await _request(world, conversation)
        original = world.sandboxes.begin_create_sandbox

        async def slow_create(**kwargs):
            await original(**kwargs)
            # Another loop gave the create up meanwhile.
            await _set(world, prewarm.id, status=PrewarmStatus.RELEASING)

        monkeypatch.setattr(world.sandboxes, "begin_create_sandbox", slow_create)

        await _handle_due(world)

        assert world.sandboxes.deletes == world.sandboxes.creates
        assert len(world.sandboxes.creates) == 1

    run(body)


def test_the_loop_prewarms_as_soon_as_it_is_rung(run, monkeypatch):
    monkeypatch.setattr(recovery, "POLL_S", 30)

    async def body(world):
        loop = asyncio.create_task(
            recovery.run_recovery(world.db, world.infra, world.redis, launch=CONFIG)
        )
        try:
            await asyncio.sleep(0.3)
            conversation = await world.make_conversation()
            prewarm = await _request(world, conversation)
            await ring_launch(world.redis, prewarm.turn_id)
            async with asyncio.timeout(2):
                while (await _get(world, prewarm.id)).status != PrewarmStatus.READY:
                    await asyncio.sleep(0.05)
        finally:
            loop.cancel()
            with pytest.raises(asyncio.CancelledError):
                await loop

    run(body)

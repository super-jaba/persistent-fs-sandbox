"""The recovery loop: launches turns, ends those their runner can't, deletes
their sandboxes, and prewarms sandboxes for turns to come.

Each API replica runs ``run_recovery``. It claims turns whose ``check_at`` has
passed (``schedule.py``): it launches a turn waiting for that
(``launch_due_turn``), and acts on any other's current status (``check_turn``).
A launch lost with its process is claimed again and retried, until the turn's
launch budget runs out. The launch doorbell (``ring_launch``) wakes a loop as
soon as a turn starts; without it, the next poll finds the turn anyway. Prewarms
(``prewarm.py``) are claimed the same way and handled by ``check_prewarm``.
A runner's heartbeat is evidence, never a verdict: a turn is failed as lost only
when a probe of its sandbox finds the runner dead, or alive but silent for long.
A conversation unlocks only once nothing can still be changing its workspace: a
``starting`` turn has had no agent run (its runner checks in first), so it fails
at once; a stopping turn becomes ``failed`` only once its sandbox is confirmed
gone. Handling is at least once, and every step is safe to repeat.
"""

import asyncio
import logging
import shlex
import uuid
from datetime import UTC, datetime, timedelta
from typing import Literal

from redis.asyncio import Redis

from core.infra.azure import AzureInfra
from core.infra.database import DatabaseSessionManager
from core.infra.database.tables import (
    Conversation,
    PrewarmStatus,
    TurnStatus,
    TurnStopReason,
)
from core.streams import forget_turn_auth, heartbeat_age, wait_for_launch
from core.workspaces import ensure_workspace_storage

from .actions import HARD_GRACE_S, finish_stopped_turn, stop_turn
from .launch import (
    TURN_LABEL,
    TURNS_DIR,
    TurnLaunchConfig,
    launch_turn,
    turn_sandbox_args,
)
from .live import announce_turn_end, announce_turn_stopped
from .prewarm import (
    PREWARM_MARGIN_S,
    DuePrewarm,
    begin_prewarm_create,
    claim_due_prewarms,
    end_prewarm_create,
    finish_released_prewarm,
    release_prewarm,
    reschedule_prewarm,
    set_prewarm_ready,
)
from .schedule import (
    DueTurn,
    claim_due_turns,
    clear_turn_check,
    release_turn_claims,
    reschedule_turn,
    schedule_unscheduled_turns,
)

logger = logging.getLogger(__name__)

type Probe = Literal["alive", "dead", "unknown"]

# A heartbeat older than this has the runner probed. The runner sends one every
# 15 s.
LEASE_S = 60
# A runner the probe finds alive, whose heartbeat is this old, is failed as lost:
# it is wedged.
SILENT_ALIVE_MAX_S = 300
# For this long after the loop starts, a stale heartbeat only has the turn looked
# at again: after an outage of every API replica, all heartbeats look stale until
# the runners send the next one.
STARTUP_GRACE_S = 60
# How long a claim lasts (the visibility timeout), and the most time spent on one
# turn; the second must be well under the first.
CLAIM_S = 120
ITEM_TIMEOUT_S = 60
# The same for a launch. Creating and deleting a sandbox may each take minutes; a
# launch cut off by its timeout is retried until the launch budget runs out.
CLAIM_LAUNCH_S = 300
LAUNCH_TIMEOUT_S = 240
# The same for a prewarm, which only asks Azure to start a sandbox. A launch
# waits for a prewarm's create at most its claim, so keep it short.
CLAIM_PREWARM_S = 60
PREWARM_TIMEOUT_S = 45
# At shutdown, how long launches in hand may still finish. ACA gives a replica
# 30 s between SIGTERM and SIGKILL.
SHUTDOWN_WAIT_S = 20
# How often due turns are claimed when no launch rings, and the most claimed at
# once.
POLL_S = 2
CLAIM_LIMIT = 50
# When to look again: while a sandbox is being deleted; after a probe found the
# runner alive or couldn't tell; at the soonest.
DELETE_RECHECK_S = 15
RECHECK_S = 30
MIN_RECHECK_S = 5


async def probe_runner(infra: AzureInfra, *, turn_id: uuid.UUID) -> Probe:
    """Check whether a turn's runner process is still alive in its sandbox.

    Args:
        infra: Azure clients.
        turn_id: Id of the turn.

    Returns:
        ``dead`` if the turn has no Running sandbox, or the runner's process is
        gone; ``alive`` if it is still there; ``unknown`` if Azure couldn't tell
        (an error or throttling).
    """
    try:
        refs = await infra.sandboxes.list_sandboxes(labels={TURN_LABEL: turn_id.hex})
        running = [ref for ref in refs if ref.state.lower() == "running"]
        if not running:
            return "dead"
        pid_file = shlex.quote(f"{TURNS_DIR}/{turn_id}.pid")
        result = await infra.sandboxes.exec(
            running[0].id, f'kill -0 "$(cat {pid_file})"'
        )
    except Exception:
        logger.warning("Couldn't probe the runner of turn %s", turn_id, exc_info=True)
        return "unknown"
    return "alive" if result.exit_code == 0 else "dead"


async def remaining_sandboxes(infra: AzureInfra, *, turn_id: uuid.UUID) -> list[str]:
    """Start deleting a turn's sandboxes, and list the ones that still exist.

    Doesn't wait for the deletes: call it again later, and only an empty list
    confirms that every sandbox is gone. A delete already in progress is left to
    finish.

    Args:
        infra: Azure clients.
        turn_id: Id of the turn.

    Returns:
        Ids of the turn's sandboxes that still exist, in any state.
    """
    refs = await infra.sandboxes.list_sandboxes(labels={TURN_LABEL: turn_id.hex})
    for ref in refs:
        if ref.state.lower() != "deleting":
            logger.info("Deleting sandbox %s of turn %s", ref.id, turn_id)
            await infra.sandboxes.begin_delete_sandbox(ref.id)
    return [ref.id for ref in refs]


async def check_turn(
    db: DatabaseSessionManager,
    infra: AzureInfra,
    redis: Redis,
    due: DueTurn,
    *,
    in_grace: bool = False,
) -> None:
    """Move a claimed turn on, from its status when claimed.

    - ``completed``/``failed``: announce the end (again, harmlessly), delete the
      sandbox, and once it is gone take the turn off the queue.
    - ``stopping``: shut the runner out (again), delete the sandbox, and once it
      is gone make the turn ``failed``.
    - ``starting`` and launched, past its deadline (the runner didn't check in
      in time): fail it (``error``); no agent has run. A turn waiting to be
      launched goes to ``launch_due_turn`` instead.
    - ``running`` past its deadline: stop it (``timeout``). With a fresh
      heartbeat: look again when it would go stale. Otherwise probe the runner:
      stop the turn (``lost``) if it is dead, or alive but silent for
      ``SILENT_ALIVE_MAX_S`` (not during the startup grace); else look again.

    A stopped turn is due again at once, so the next claim handles its stopping,
    or deletes the sandbox of one that failed outright.
    Every step is safe to repeat and to run twice at once.

    Args:
        db: Database to open sessions on.
        infra: Azure clients.
        redis: Redis client.
        due: The claimed turn.
        in_grace: The loop has only just started (see ``STARTUP_GRACE_S``).

    Raises:
        TurnNotFoundError: If the turn was deleted meanwhile.
    """
    match due.status:
        case TurnStatus.COMPLETED | TurnStatus.FAILED:
            await announce_turn_end(redis, due.id, due.status)
            if await remaining_sandboxes(infra, turn_id=due.id):
                await _reschedule(db, due, DELETE_RECHECK_S)
                return
            async with db.session() as session:
                await clear_turn_check(session, turn_id=due.id)
        case TurnStatus.STOPPING:
            await _forget_auth(redis, due.id)
            if await remaining_sandboxes(infra, turn_id=due.id):
                await _reschedule(db, due, DELETE_RECHECK_S)
                return
            async with db.session() as session:
                failed = await finish_stopped_turn(session, turn_id=due.id)
            if failed is not None:
                await announce_turn_end(redis, due.id, TurnStatus.FAILED)
        case TurnStatus.STARTING:
            if due.past_deadline:
                await _stop(db, redis, due, TurnStopReason.ERROR)
            else:
                await _reschedule(db, due, due.deadline_in_s)
        case TurnStatus.RUNNING:
            await _check_running(db, infra, redis, due, in_grace=in_grace)


async def launch_due_turn(
    db: DatabaseSessionManager,
    infra: AzureInfra,
    redis: Redis,
    due: DueTurn,
    *,
    launch: TurnLaunchConfig | None,
) -> None:
    """Launch a claimed turn that is waiting to be launched.

    Past its launch budget, or without a ``launch`` config, the turn is failed
    (``error``) instead. A launch that fails fails the turn; one cut off midway
    (a timeout, or the process dying) leaves it waiting, to be claimed and
    launched again: ``launch_turn`` is safe to repeat.

    Args:
        db: Database to open sessions on.
        infra: Azure clients.
        redis: Redis client.
        due: The claimed turn, ``starting`` with no sandbox when claimed.
        launch: How turns are run. None when the API has no
            ``INTERNAL_BASE_URL``: every turn is then failed.
    """
    if due.past_deadline:
        logger.warning("Turn %s wasn't launched within its budget", due.id)
        await _stop(db, redis, due, TurnStopReason.ERROR)
        return
    if launch is None:
        logger.error("Can't launch turn %s: API_INTERNAL_BASE_URL is not set", due.id)
        await _stop(db, redis, due, TurnStopReason.ERROR)
        return
    await launch_turn(db, infra, redis, turn_id=due.id, config=launch)


async def check_prewarm(
    db: DatabaseSessionManager,
    infra: AzureInfra,
    due: DuePrewarm,
    *,
    launch: TurnLaunchConfig | None,
) -> None:
    """Move a claimed prewarm on, from its status when claimed.

    - ``pending``: create its sandbox, unless the conversation has an active
      turn, or its workspace has any sandbox already (a turn running from another
      tab, or the last turn's sandbox still going away): then it is ``failed``,
      and no sandbox is touched. The create isn't waited for: the prewarm is
      ``ready`` once Azure accepts it, adoptable until ``PREWARM_IDLE_S`` after
      it was asked for, or while the sandbox's lifetime still fits a whole turn
      if that ends sooner.
    - ``creating`` past its claim (the loop creating it died), or ``ready`` past
      ``expires_at``: give it up (``releasing``).
    - ``releasing``: delete its own sandbox, the one labelled with its reserved
      turn id; once it is gone, it is ``released``.

    Every step is safe to repeat and to run twice at once.

    Args:
        db: Database to open sessions on.
        infra: Azure clients.
        due: The claimed prewarm.
        launch: How turns are run. None when the API has no
            ``INTERNAL_BASE_URL``: a pending prewarm then fails.
    """
    match due.status:
        case PrewarmStatus.PENDING:
            await _create_prewarm(db, infra, due, launch=launch)
        case PrewarmStatus.CREATING | PrewarmStatus.READY:
            async with db.session() as session:
                await release_prewarm(
                    session, prewarm_id=due.id, seen_status=due.status
                )
        case PrewarmStatus.RELEASING:
            if await remaining_sandboxes(infra, turn_id=due.turn_id):
                async with db.session() as session:
                    await reschedule_prewarm(
                        session,
                        prewarm_id=due.id,
                        seen_status=due.status,
                        delay_s=DELETE_RECHECK_S,
                    )
                return
            async with db.session() as session:
                await finish_released_prewarm(session, prewarm_id=due.id)
            logger.info("Released prewarm %s", due.id)


async def run_recovery(
    db: DatabaseSessionManager,
    infra: AzureInfra,
    redis: Redis,
    *,
    launch: TurnLaunchConfig | None,
    concurrency: int = 20,
    launch_concurrency: int = 20,
) -> None:
    """Claim due turns and handle them, until cancelled.

    Each pass claims turns waiting to be launched, up to its free launch slots,
    and runs ``launch_due_turn`` on each in the background, limited to
    ``LAUNCH_TIMEOUT_S``. Due prewarms take the launch slots left, and run
    ``check_prewarm`` limited to ``PREWARM_TIMEOUT_S``. Then it claims the other
    due turns, up to its free check slots, and runs ``check_turn`` on each,
    limited to ``ITEM_TIMEOUT_S``. Separate slots keep slow launches from holding
    up stops and probes. Passes run every ``POLL_S``, or as soon as a launch
    rings. A turn whose handling fails is looked at again ``RECHECK_S`` later; a
    failed claim is logged and retried. Safe to run in several processes at once.

    Cancelling it cancels the checks and prewarms in hand at once, and gives the
    launches in hand ``SHUTDOWN_WAIT_S`` to finish; the launches it then cancels
    are due again at once, for another process to retry. Any other claim expires
    after its length and another process picks the turn or prewarm up.

    Example::

        recovery = asyncio.create_task(run_recovery(db, azure, redis, launch=config))
        ...
        recovery.cancel()  # at shutdown
        with suppress(asyncio.CancelledError):
            await recovery

    Args:
        db: Database to open sessions on.
        infra: Azure clients.
        redis: Redis client.
        launch: How turns are run. None when the API has no
            ``INTERNAL_BASE_URL``: every turn is then failed at launch.
        concurrency: Most turns checked at once.
        launch_concurrency: Most turns launched at once.
    """
    loop = asyncio.get_running_loop()
    grace_until = loop.time() + STARTUP_GRACE_S
    checks: set[asyncio.Task[None]] = set()
    launches: dict[asyncio.Task[None], uuid.UUID] = {}
    prewarms: set[asyncio.Task[None]] = set()
    try:
        await _schedule_unscheduled(db)
        while True:
            free = min(launch_concurrency - len(launches), CLAIM_LIMIT)
            if free > 0:
                for due in await _claim(db, free, launches=True):
                    task = asyncio.create_task(
                        _handle_launch(db, infra, redis, due, launch=launch),
                        name=f"launch-{due.id}",
                    )
                    launches[task] = due.id
                    task.add_done_callback(launches.pop)
            # Prewarms get the launch slots launches left: turns come first.
            free = min(launch_concurrency - len(launches) - len(prewarms), CLAIM_LIMIT)
            if free > 0:
                for due in await _claim_prewarms(db, free):
                    task = asyncio.create_task(
                        _handle_prewarm(db, infra, due, launch=launch),
                        name=f"prewarm-{due.id}",
                    )
                    prewarms.add(task)
                    task.add_done_callback(prewarms.discard)
            free = min(concurrency - len(checks), CLAIM_LIMIT)
            if free > 0:
                in_grace = loop.time() < grace_until
                for due in await _claim(db, free):
                    task = asyncio.create_task(
                        _handle(db, infra, redis, due, in_grace=in_grace),
                        name=f"recover-{due.id}",
                    )
                    checks.add(task)
                    task.add_done_callback(checks.discard)
            await wait_for_launch(redis, POLL_S)
    finally:
        # A prewarm cut off here is given up once its claim ends.
        for task in checks | prewarms:
            task.cancel()
        await asyncio.gather(*checks, *prewarms, return_exceptions=True)
        await _abandon_launches(db, dict(launches))


async def _check_running(
    db: DatabaseSessionManager,
    infra: AzureInfra,
    redis: Redis,
    due: DueTurn,
    *,
    in_grace: bool,
) -> None:
    if due.past_deadline:
        await _stop(db, redis, due, TurnStopReason.TIMEOUT)
        return
    try:
        age = await heartbeat_age(redis, due.id)
    except Exception:
        logger.warning("Couldn't read the heartbeat of turn %s", due.id, exc_info=True)
        age = None
    if age is not None and age < LEASE_S:
        await _reschedule(db, due, LEASE_S - age)
        return
    probe = await probe_runner(infra, turn_id=due.id)
    if probe == "dead":
        logger.warning("The runner of turn %s is gone", due.id)
        await _stop(db, redis, due, TurnStopReason.LOST)
    elif (
        probe == "alive"
        and age is not None
        and age >= SILENT_ALIVE_MAX_S
        and not in_grace
    ):
        logger.warning("The runner of turn %s is silent for %.0f s", due.id, age)
        await _stop(db, redis, due, TurnStopReason.LOST)
    else:
        # No heartbeat at all is never a verdict: Redis may have lost it.
        await _reschedule(db, due, RECHECK_S)


async def _create_prewarm(
    db: DatabaseSessionManager,
    infra: AzureInfra,
    due: DuePrewarm,
    *,
    launch: TurnLaunchConfig | None,
) -> None:
    if launch is None:
        logger.error("Can't prewarm %s: API_INTERNAL_BASE_URL is not set", due.id)
        async with db.session() as session:
            if await begin_prewarm_create(
                session, prewarm_id=due.id, claim_s=CLAIM_PREWARM_S
            ):
                await end_prewarm_create(session, prewarm_id=due.id, released=False)
        return
    async with db.session() as session:
        if not await begin_prewarm_create(
            session, prewarm_id=due.id, claim_s=CLAIM_PREWARM_S
        ):
            logger.info("Prewarm %s not needed: a turn is active", due.id)
            return
    created = False
    try:
        async with db.session() as session:
            conversation = await session.get(Conversation, due.conversation_id)
            assert conversation is not None
            workspace = await ensure_workspace_storage(
                session, infra, workspace_id=conversation.workspace_id
            )
            volume, workspace_labels = workspace.storage_name, workspace.sandbox_labels
        if await infra.sandboxes.list_sandboxes(labels=workspace_labels):
            # Maybe a turn running from another tab: never touch its sandbox.
            logger.info("Prewarm %s not created: %s has a sandbox", due.id, volume)
            async with db.session() as session:
                await end_prewarm_create(session, prewarm_id=due.id, released=False)
            return
        created = True
        await infra.sandboxes.begin_create_sandbox(
            **turn_sandbox_args(
                volume=volume,
                workspace_labels=workspace_labels,
                turn_id=due.turn_id,
                config=launch,
            )
        )
        refs = await infra.sandboxes.list_sandboxes(
            labels={TURN_LABEL: due.turn_id.hex}
        )
    except Exception:
        logger.exception("Couldn't prewarm %s", due.id)
        async with db.session() as session:
            await end_prewarm_create(session, prewarm_id=due.id, released=created)
        return
    ref = refs[0] if refs else None
    born = ref.created_at if ref is not None and ref.created_at else datetime.now(UTC)
    usable_until = born + timedelta(
        seconds=launch.sandbox_lifetime_s
        - launch.timeout_s
        - HARD_GRACE_S
        - PREWARM_MARGIN_S
    )
    async with db.session() as session:
        status = await set_prewarm_ready(
            session,
            prewarm_id=due.id,
            sandbox_id=ref.id if ref is not None else None,
            usable_until=usable_until,
        )
    if status is None:
        # Given up while it was created: its sandbox must not outlive it.
        logger.warning("Prewarm %s was given up while it was created", due.id)
        await remaining_sandboxes(infra, turn_id=due.turn_id)
    else:
        logger.info("Prewarm %s is %s (sandbox %s)", due.id, status, ref and ref.id)


async def _stop(
    db: DatabaseSessionManager, redis: Redis, due: DueTurn, reason: TurnStopReason
) -> None:
    async with db.session() as session:
        stopped = await stop_turn(session, turn_id=due.id, stop_reason=reason)
        # stop_turn loaded the turn before committing: reading it does no IO.
        if stopped is not None:
            await announce_turn_stopped(redis, stopped)


async def _reschedule(db: DatabaseSessionManager, due: DueTurn, delay_s: float) -> None:
    # An active turn is looked at again by its deadline at the latest; and never
    # so soon that the loop spins on a turn.
    if due.status in (TurnStatus.STARTING, TurnStatus.RUNNING):
        delay_s = min(delay_s, due.deadline_in_s)
    async with db.session() as session:
        await reschedule_turn(
            session,
            turn_id=due.id,
            seen_status=due.status,
            delay_s=max(delay_s, MIN_RECHECK_S),
        )


async def _forget_auth(redis: Redis, turn_id: uuid.UUID) -> None:
    # Best-effort: deleting the sandbox is what fences the runner for certain.
    try:
        await forget_turn_auth(redis, turn_id)
    except Exception:
        logger.warning("Couldn't drop the token of turn %s", turn_id, exc_info=True)


async def _handle(
    db: DatabaseSessionManager,
    infra: AzureInfra,
    redis: Redis,
    due: DueTurn,
    *,
    in_grace: bool,
) -> None:
    try:
        async with asyncio.timeout(ITEM_TIMEOUT_S):
            await check_turn(db, infra, redis, due, in_grace=in_grace)
    except Exception:
        logger.exception("Couldn't check turn %s (%s)", due.id, due.status)
        try:
            await _reschedule(db, due, RECHECK_S)
        except Exception:
            # The claim expires anyway, after CLAIM_S.
            logger.exception("Couldn't reschedule turn %s", due.id)


async def _handle_launch(
    db: DatabaseSessionManager,
    infra: AzureInfra,
    redis: Redis,
    due: DueTurn,
    *,
    launch: TurnLaunchConfig | None,
) -> None:
    try:
        async with asyncio.timeout(LAUNCH_TIMEOUT_S):
            await launch_due_turn(db, infra, redis, due, launch=launch)
    except Exception:
        logger.exception("Couldn't launch turn %s", due.id)
        try:
            await _reschedule(db, due, RECHECK_S)
        except Exception:
            # The claim expires anyway, after CLAIM_LAUNCH_S.
            logger.exception("Couldn't reschedule turn %s", due.id)


async def _handle_prewarm(
    db: DatabaseSessionManager,
    infra: AzureInfra,
    due: DuePrewarm,
    *,
    launch: TurnLaunchConfig | None,
) -> None:
    try:
        async with asyncio.timeout(PREWARM_TIMEOUT_S):
            await check_prewarm(db, infra, due, launch=launch)
    except Exception:
        logger.exception("Couldn't handle prewarm %s (%s)", due.id, due.status)
        try:
            async with db.session() as session:
                await reschedule_prewarm(
                    session,
                    prewarm_id=due.id,
                    seen_status=due.status,
                    delay_s=RECHECK_S,
                )
        except Exception:
            # The claim expires anyway, after CLAIM_PREWARM_S.
            logger.exception("Couldn't reschedule prewarm %s", due.id)


async def _claim_prewarms(db: DatabaseSessionManager, limit: int) -> list[DuePrewarm]:
    try:
        async with db.session() as session:
            return await claim_due_prewarms(
                session, limit=limit, claim_s=CLAIM_PREWARM_S
            )
    except Exception:
        logger.exception("Couldn't claim due prewarms")
        return []


async def _abandon_launches(
    db: DatabaseSessionManager, launches: dict[asyncio.Task[None], uuid.UUID]
) -> None:
    if not launches:
        return
    _, pending = await asyncio.wait(launches, timeout=SHUTDOWN_WAIT_S)
    for task in pending:
        logger.warning("Cancelling the launch of turn %s at shutdown", launches[task])
        task.cancel()
    await asyncio.gather(*pending, return_exceptions=True)
    try:
        async with db.session() as session:
            await release_turn_claims(
                session, turn_ids=[launches[task] for task in pending]
            )
    except Exception:
        # Their claims expire anyway, after CLAIM_LAUNCH_S.
        logger.exception("Couldn't release the launches cancelled at shutdown")


async def _claim(
    db: DatabaseSessionManager, limit: int, *, launches: bool = False
) -> list[DueTurn]:
    try:
        async with db.session() as session:
            return await claim_due_turns(
                session,
                limit=limit,
                claim_s=CLAIM_LAUNCH_S if launches else CLAIM_S,
                launches=launches,
            )
    except Exception:
        logger.exception("Couldn't claim due turns")
        return []


async def _schedule_unscheduled(db: DatabaseSessionManager) -> None:
    try:
        async with db.session() as session:
            queued = await schedule_unscheduled_turns(session)
    except Exception:
        logger.exception("Couldn't queue unscheduled turns")
        return
    if queued:
        logger.warning("Queued %d active turns that had no check scheduled", queued)

"""Sandbox prewarms: a conversation's next sandbox, created while the user types.

A prewarm is a row the recovery loop drives, like a turn's launch
(``schedule.py``): it is queued by ``check_at``, claimed with a visibility
timeout, and every status change is a conditional update, safe to repeat. Its
sandbox is labelled with a turn id reserved for the next turn, as that turn's own
sandbox would be; ``start_turn`` gives that id to the turn that adopts it, and
from then on the turn's machinery owns the sandbox. A prewarm never touches a
sandbox but its own. Postgres only, and Postgres's clock only.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import exists, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from core.infra.database.tables import (
    ACTIVE_TURN_STATUSES,
    LIVE_PREWARM_STATUSES,
    PrewarmStatus,
    SandboxPrewarm,
    Turn,
)

# How long a prewarm may wait for its turn: a sandbox nobody uses costs cores.
PREWARM_IDLE_S = 300
# Extra lifetime a prewarmed sandbox must have left beyond a whole turn, so the
# launch itself fits too.
PREWARM_MARGIN_S = 120


@dataclass(frozen=True)
class DuePrewarm:
    """A prewarm the recovery loop has claimed, as it was when claimed.

    Attributes:
        id: Id of the prewarm.
        conversation_id: Id of its conversation.
        turn_id: The turn id it reserved; its sandbox carries it as a label.
        status: Its status when claimed.
    """

    id: uuid.UUID
    conversation_id: uuid.UUID
    turn_id: uuid.UUID
    status: PrewarmStatus


async def claim_due_prewarms(
    session: AsyncSession, *, limit: int, claim_s: float
) -> list[DuePrewarm]:
    """Claim live prewarms whose ``check_at`` has passed, oldest first.

    Works like ``claim_due_turns``: a claim moves ``check_at`` ``claim_s`` ahead,
    and rows locked by another claimer are skipped.

    Args:
        session: Session to write with. It is committed.
        limit: Most prewarms to claim.
        claim_s: How long the claim lasts, in seconds.

    Returns:
        The claimed prewarms.
    """
    due = (
        select(SandboxPrewarm.id)
        .where(
            SandboxPrewarm.check_at <= func.now(),
            SandboxPrewarm.status.in_(LIVE_PREWARM_STATUSES),
        )
        .order_by(SandboxPrewarm.check_at)
        .limit(limit)
        .with_for_update(skip_locked=True)
    )
    rows = await session.execute(
        update(SandboxPrewarm)
        .where(SandboxPrewarm.id.in_(due.scalar_subquery()))
        .values(check_at=func.now() + timedelta(seconds=claim_s))
        .returning(
            SandboxPrewarm.id,
            SandboxPrewarm.conversation_id,
            SandboxPrewarm.turn_id,
            SandboxPrewarm.status,
        )
    )
    claimed = [
        DuePrewarm(
            id=prewarm_id,
            conversation_id=conversation_id,
            turn_id=turn_id,
            status=status,
        )
        for prewarm_id, conversation_id, turn_id, status in rows
    ]
    await session.commit()
    return claimed


async def begin_prewarm_create(
    session: AsyncSession, *, prewarm_id: uuid.UUID, claim_s: float
) -> bool:
    """Make a ``pending`` prewarm ``creating``, unless a turn got there first.

    A conversation with an active turn has its sandbox already: the prewarm is
    ``failed`` instead. ``start_turn`` updates the same row, so of a turn starting
    and this at the same moment, whichever commits first wins.

    Args:
        session: Session to write with. It is committed.
        prewarm_id: Id of the prewarm.
        claim_s: How long the create may take before another loop gives it up.

    Returns:
        Whether the caller may now create the sandbox.
    """
    active_turn = exists().where(
        Turn.conversation_id == SandboxPrewarm.conversation_id,
        Turn.status.in_(ACTIVE_TURN_STATUSES),
    )
    taken = await session.scalar(
        update(SandboxPrewarm)
        .where(
            SandboxPrewarm.id == prewarm_id,
            SandboxPrewarm.status == PrewarmStatus.PENDING,
            ~active_turn,
        )
        .values(
            status=PrewarmStatus.CREATING,
            check_at=func.now() + timedelta(seconds=claim_s),
        )
        .returning(SandboxPrewarm.id)
    )
    if taken is None:
        await session.execute(
            update(SandboxPrewarm)
            .where(
                SandboxPrewarm.id == prewarm_id,
                SandboxPrewarm.status == PrewarmStatus.PENDING,
            )
            .values(status=PrewarmStatus.FAILED, check_at=None)
        )
    await session.commit()
    return taken is not None


async def set_prewarm_ready(
    session: AsyncSession,
    *,
    prewarm_id: uuid.UUID,
    sandbox_id: str | None,
    usable_until: datetime,
) -> PrewarmStatus | None:
    """Record a prewarm's sandbox once Azure has accepted its create.

    A ``creating`` prewarm becomes ``ready``, adoptable until ``usable_until`` at
    the latest, and due then. One adopted while it was being created only gets
    its sandbox recorded, which ends its turn's wait (``prewarm_create_in_flight``).

    Args:
        session: Session to write with. It is committed.
        prewarm_id: Id of the prewarm.
        sandbox_id: Id of its sandbox, if Azure listed it already.
        usable_until: The last moment its sandbox can still fit a whole turn.

    Returns:
        The prewarm's status now (``ready`` or ``adopted``), or None if it was
        neither ``creating`` nor ``adopted`` (given up meanwhile).
    """
    expires_at = func.least(SandboxPrewarm.expires_at, usable_until)
    status = await session.scalar(
        update(SandboxPrewarm)
        .where(
            SandboxPrewarm.id == prewarm_id,
            SandboxPrewarm.status == PrewarmStatus.CREATING,
        )
        .values(
            status=PrewarmStatus.READY,
            sandbox_id=sandbox_id,
            expires_at=expires_at,
            check_at=expires_at,
        )
        .returning(SandboxPrewarm.status)
    )
    if status is None:
        status = await session.scalar(
            update(SandboxPrewarm)
            .where(
                SandboxPrewarm.id == prewarm_id,
                SandboxPrewarm.status == PrewarmStatus.ADOPTED,
            )
            .values(sandbox_id=sandbox_id, check_at=None)
            .returning(SandboxPrewarm.status)
        )
    await session.commit()
    return status


async def end_prewarm_create(
    session: AsyncSession, *, prewarm_id: uuid.UUID, released: bool
) -> None:
    """End a create that won't record a sandbox.

    A ``creating`` prewarm becomes ``failed`` when nothing was created
    (``released`` False), or ``releasing`` when a sandbox may exist, so the
    recovery loop deletes it. One adopted meanwhile just ends its turn's wait:
    the launch finds whatever sandbox there is.

    Args:
        session: Session to write with. It is committed.
        prewarm_id: Id of the prewarm.
        released: A sandbox may have been created (the create failed midway).
    """
    await session.execute(
        update(SandboxPrewarm)
        .where(
            SandboxPrewarm.id == prewarm_id,
            SandboxPrewarm.status == PrewarmStatus.CREATING,
        )
        .values(
            status=PrewarmStatus.RELEASING if released else PrewarmStatus.FAILED,
            check_at=func.now() if released else None,
        )
    )
    await session.execute(
        update(SandboxPrewarm)
        .where(
            SandboxPrewarm.id == prewarm_id,
            SandboxPrewarm.status == PrewarmStatus.ADOPTED,
        )
        .values(check_at=None)
    )
    await session.commit()


async def release_prewarm(
    session: AsyncSession, *, prewarm_id: uuid.UUID, seen_status: PrewarmStatus
) -> None:
    """Give up a prewarm nobody adopted in time: it becomes ``releasing``.

    Nothing changes if its status is no longer ``seen_status``: a turn adopted it,
    or the create finished, meanwhile.

    Args:
        session: Session to write with. It is committed.
        prewarm_id: Id of the prewarm.
        seen_status: The status the caller acted on: ``ready`` past its
            ``expires_at``, or ``creating`` past its claim.
    """
    await session.execute(
        update(SandboxPrewarm)
        .where(SandboxPrewarm.id == prewarm_id, SandboxPrewarm.status == seen_status)
        .values(status=PrewarmStatus.RELEASING, check_at=func.now())
    )
    await session.commit()


async def finish_released_prewarm(
    session: AsyncSession, *, prewarm_id: uuid.UUID
) -> None:
    """Make a ``releasing`` prewarm ``released``, once its sandbox is gone.

    Args:
        session: Session to write with. It is committed.
        prewarm_id: Id of the prewarm.
    """
    await session.execute(
        update(SandboxPrewarm)
        .where(
            SandboxPrewarm.id == prewarm_id,
            SandboxPrewarm.status == PrewarmStatus.RELEASING,
        )
        .values(status=PrewarmStatus.RELEASED, check_at=None)
    )
    await session.commit()


async def reschedule_prewarm(
    session: AsyncSession,
    *,
    prewarm_id: uuid.UUID,
    seen_status: PrewarmStatus,
    delay_s: float,
) -> None:
    """Have the recovery loop look at a prewarm again later, unless it moved on.

    Args:
        session: Session to write with. It is committed.
        prewarm_id: Id of the prewarm.
        seen_status: The status the caller acted on.
        delay_s: How long from now, in seconds.
    """
    await session.execute(
        update(SandboxPrewarm)
        .where(SandboxPrewarm.id == prewarm_id, SandboxPrewarm.status == seen_status)
        .values(check_at=func.now() + timedelta(seconds=delay_s))
    )
    await session.commit()


async def take_prewarm(
    session: AsyncSession, *, conversation_id: uuid.UUID
) -> uuid.UUID | None:
    """Adopt the conversation's prewarm for a turn being started, if it can be.

    A prewarm still ``creating``, or ``ready`` and not past ``expires_at``, is
    ``adopted``: the caller creates the turn with the returned id, which its
    sandbox is labelled with. Otherwise a ``pending`` one is ``released`` (nothing
    was created; a cold launch is as fast), and an expired ``ready`` one is
    ``releasing``, due at once. Doesn't commit: call it in the transaction that
    creates the turn, so the two stand or fall together.

    Args:
        session: Session to write with. It is left uncommitted.
        conversation_id: Id of the conversation the turn belongs to.

    Returns:
        The id the turn must have, or None if no prewarm was adopted.
    """
    of_conversation = SandboxPrewarm.conversation_id == conversation_id
    # Still creating: keep check_at, the end of the create's claim, which the
    # launch waits for at most.
    turn_id = await session.scalar(
        update(SandboxPrewarm)
        .where(of_conversation, SandboxPrewarm.status == PrewarmStatus.CREATING)
        .values(status=PrewarmStatus.ADOPTED)
        .returning(SandboxPrewarm.turn_id)
    )
    if turn_id is None:
        turn_id = await session.scalar(
            update(SandboxPrewarm)
            .where(
                of_conversation,
                SandboxPrewarm.status == PrewarmStatus.READY,
                SandboxPrewarm.expires_at > func.now(),
            )
            .values(status=PrewarmStatus.ADOPTED, check_at=None)
            .returning(SandboxPrewarm.turn_id)
        )
    if turn_id is not None:
        return turn_id
    await session.execute(
        update(SandboxPrewarm)
        .where(of_conversation, SandboxPrewarm.status == PrewarmStatus.PENDING)
        .values(status=PrewarmStatus.RELEASED, check_at=None)
    )
    await session.execute(
        update(SandboxPrewarm)
        .where(of_conversation, SandboxPrewarm.status == PrewarmStatus.READY)
        .values(status=PrewarmStatus.RELEASING, check_at=func.now())
    )
    return None


async def prewarm_create_in_flight(
    session: AsyncSession, *, conversation_id: uuid.UUID
) -> bool:
    """Whether a prewarm of the conversation may still be creating a sandbox.

    True while a ``creating`` prewarm, or one adopted while creating, hasn't
    recorded its sandbox and its claim hasn't ended. A launch waits until it is
    False before it lists the workspace's sandboxes, so it sees that sandbox.

    Args:
        session: Session to read with.
        conversation_id: Id of the conversation.

    Returns:
        Whether to wait.
    """
    return bool(
        await session.scalar(
            select(
                exists().where(
                    SandboxPrewarm.conversation_id == conversation_id,
                    SandboxPrewarm.status.in_(
                        (PrewarmStatus.CREATING, PrewarmStatus.ADOPTED)
                    ),
                    SandboxPrewarm.sandbox_id.is_(None),
                    SandboxPrewarm.check_at > func.now(),
                )
            )
        )
    )

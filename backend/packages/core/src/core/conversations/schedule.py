"""The recovery loop's queue: turns whose ``check_at`` has passed.

Every status change sets ``check_at`` in its own transaction; the loop claims due
turns here and moves ``check_at`` on. Postgres only, and Postgres's clock only.
"""

import uuid
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import extract, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from core.infra.database.tables import (
    ACTIVE_TURN_STATUSES,
    FINISHED_TURN_STATUSES,
    Turn,
    TurnStatus,
)

# Deadline of an active turn created before turns had one.
_LEGACY_DEADLINE = timedelta(hours=1)


@dataclass(frozen=True)
class DueTurn:
    """A turn the recovery loop has claimed, as it was when claimed.

    Attributes:
        id: Id of the turn.
        status: Its status when claimed.
        deadline_in_s: Seconds until its deadline (``Turn.deadline_at``); zero or
            less once it has passed. Measured by Postgres's clock.
    """

    id: uuid.UUID
    status: TurnStatus
    deadline_in_s: float

    @property
    def past_deadline(self) -> bool:
        """Whether the turn's deadline has passed."""
        return self.deadline_in_s <= 0


async def claim_due_turns(
    session: AsyncSession, *, limit: int, claim_s: float
) -> list[DueTurn]:
    """Claim turns whose ``check_at`` has passed, oldest first.

    A claim moves ``check_at`` ``claim_s`` ahead, like a queue's visibility
    timeout: if the claimer dies, the turn comes back once that has passed. Rows
    locked by another claimer at the same moment are skipped, so replicas never
    claim the same turn at once.

    Args:
        session: Session to write with. It is committed.
        limit: Most turns to claim.
        claim_s: How long the claim lasts, in seconds.

    Returns:
        The claimed turns.
    """
    due = (
        select(Turn.id)
        .where(Turn.check_at <= func.now())
        .order_by(Turn.check_at)
        .limit(limit)
        .with_for_update(skip_locked=True)
    )
    rows = await session.execute(
        update(Turn)
        .where(Turn.id.in_(due.scalar_subquery()))
        .values(check_at=func.now() + timedelta(seconds=claim_s))
        .returning(
            Turn.id,
            Turn.status,
            extract("epoch", Turn.deadline_at - func.now()),
        )
    )
    claimed = [
        DueTurn(id=turn_id, status=status, deadline_in_s=float(deadline_in_s or 0))
        for turn_id, status, deadline_in_s in rows
    ]
    await session.commit()
    return claimed


async def reschedule_turn(
    session: AsyncSession,
    *,
    turn_id: uuid.UUID,
    seen_status: TurnStatus,
    delay_s: float,
) -> None:
    """Have the recovery loop look at a turn again later, unless it has moved on.

    Nothing changes if the turn's status is no longer ``seen_status``: whatever
    changed it has already set ``check_at``, and pushing that back would delay
    what it scheduled.

    Args:
        session: Session to write with. It is committed.
        turn_id: Id of the turn.
        seen_status: The status the caller acted on.
        delay_s: How long from now, in seconds.
    """
    await session.execute(
        update(Turn)
        .where(Turn.id == turn_id, Turn.status == seen_status)
        .values(check_at=func.now() + timedelta(seconds=delay_s))
    )
    await session.commit()


async def clear_turn_check(session: AsyncSession, *, turn_id: uuid.UUID) -> None:
    """Take a finished turn off the recovery loop's queue: nothing is pending.

    An active turn is never taken off.

    Args:
        session: Session to write with. It is committed.
        turn_id: Id of the turn.
    """
    await session.execute(
        update(Turn)
        .where(Turn.id == turn_id, Turn.status.in_(FINISHED_TURN_STATUSES))
        .values(check_at=None)
    )
    await session.commit()


async def schedule_unscheduled_turns(session: AsyncSession) -> int:
    """Queue every active turn that has no ``check_at``, giving each a deadline.

    Only turns created before the recovery loop existed are like that: every
    status change sets ``check_at``. Those get a deadline an hour after they
    started. Run it once when the loop starts.

    Args:
        session: Session to write with. It is committed.

    Returns:
        How many turns were queued.
    """
    result = await session.execute(
        update(Turn)
        .where(Turn.status.in_(ACTIVE_TURN_STATUSES), Turn.check_at.is_(None))
        .values(
            check_at=func.now(),
            deadline_at=func.coalesce(
                Turn.deadline_at, Turn.started_at + _LEGACY_DEADLINE
            ),
        )
    )
    await session.commit()
    # An UPDATE's result is a CursorResult; the session's type says less.
    return result.rowcount  # pyright: ignore[reportAttributeAccessIssue]

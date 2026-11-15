import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import DateTime, Enum, ForeignKey, Index, String, Uuid, text
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base
from .mixins import IdMixin, TimestampedMixin


class PrewarmStatus(StrEnum):
    """Lifecycle of a sandbox prewarm.

    ``pending`` until the recovery loop takes it, ``creating`` while it asks Azure
    for the sandbox, then ``ready``. A turn started meanwhile takes a ``creating``
    or unexpired ``ready`` prewarm (``adopted``) and owns its sandbox from then on.
    One that isn't taken in time is ``releasing`` until its sandbox is gone, then
    ``released``. A prewarm refused before it created anything (the conversation
    had an active turn, or its workspace already had a sandbox) is ``failed``:
    it touches no sandbox but its own.

    A conversation has at most one prewarm in ``LIVE_PREWARM_STATUSES``.
    """

    PENDING = "pending"
    CREATING = "creating"
    READY = "ready"
    ADOPTED = "adopted"
    FAILED = "failed"
    RELEASING = "releasing"
    RELEASED = "released"


LIVE_PREWARM_STATUSES = (
    PrewarmStatus.PENDING,
    PrewarmStatus.CREATING,
    PrewarmStatus.READY,
    PrewarmStatus.RELEASING,
)


class SandboxPrewarm(IdMixin, TimestampedMixin, Base):
    """A sandbox created ahead of a conversation's next turn, to start it sooner.

    Attributes:
        conversation_id: Id of the conversation the next turn will belong to.
        turn_id: Id reserved for that turn. The sandbox is labelled with it, as a
            turn's own sandbox is, and the turn that adopts the prewarm gets it.
        status: Where the prewarm is in its lifecycle.
        sandbox_id: Id of the sandbox, once Azure has accepted the create.
        expires_at: Until when a turn may adopt it: soon after it was asked for,
            and never so late that the sandbox's lifetime can't fit a whole turn.
        check_at: When the recovery loop next looks at it; None once nothing is
            pending. While ``creating``, when the create's claim ends.
    """

    __tablename__ = "sandbox_prewarms"
    __table_args__ = (
        Index(
            "uq_sandbox_prewarms_one_live_per_conversation",
            "conversation_id",
            unique=True,
            postgresql_where=text(
                "status IN ("
                + ", ".join(f"'{status.value}'" for status in LIVE_PREWARM_STATUSES)
                + ")"
            ),
        ),
        # The recovery loop's queue of prewarms, like ix_turns_check_at.
        Index(
            "ix_sandbox_prewarms_check_at",
            "check_at",
            postgresql_where=text("check_at IS NOT NULL"),
        ),
    )

    conversation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), index=True
    )
    turn_id: Mapped[uuid.UUID] = mapped_column(Uuid, unique=True, default=uuid.uuid7)
    # VARCHAR, not a native enum, so adding a status needs no ALTER TYPE.
    status: Mapped[PrewarmStatus] = mapped_column(
        Enum(
            PrewarmStatus,
            native_enum=False,
            length=16,
            values_callable=lambda statuses: [status.value for status in statuses],
        ),
        default=PrewarmStatus.PENDING,
    )
    sandbox_id: Mapped[str | None] = mapped_column(String(64))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    check_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

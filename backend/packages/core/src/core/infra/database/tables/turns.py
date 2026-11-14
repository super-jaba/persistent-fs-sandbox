import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    DateTime,
    Enum,
    ForeignKey,
    Index,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base
from .mixins import IdMixin, TimestampedMixin


class TurnStatus(StrEnum):
    """Lifecycle of a turn.

    ``starting`` while its sandbox is acquired and its runner started, then
    ``running`` once the runner checks in, which it does before the agent does
    anything; then ``completed``. A turn is only finished once nothing can still
    be changing the workspace:

    - Stopped while ``starting``, no agent has run, so it is ``failed`` at once;
      a runner that checks in later is turned away.
    - A ``running`` turn that fails or is cancelled goes ``stopping`` first: its
      runner is shut out at once, but a tool it started may still run, so only
      once its sandbox is confirmed gone does the recovery loop make it
      ``failed``.

    A conversation has at most one turn in ``ACTIVE_TURN_STATUSES``, ``stopping``
    included.
    """

    STARTING = "starting"
    RUNNING = "running"
    STOPPING = "stopping"
    COMPLETED = "completed"
    FAILED = "failed"


class TurnStopReason(StrEnum):
    """Why a turn is stopping or ended as ``failed``, stored in ``Turn.stop_reason``."""

    TIMEOUT = "timeout"
    LOST = "lost"
    LOG_UNAVAILABLE = "log_unavailable"
    HISTORY_UNAVAILABLE = "history_unavailable"
    CANCELLED = "cancelled"
    ERROR = "error"


ACTIVE_TURN_STATUSES = (TurnStatus.STARTING, TurnStatus.RUNNING, TurnStatus.STOPPING)
FINISHED_TURN_STATUSES = (TurnStatus.COMPLETED, TurnStatus.FAILED)


class Turn(IdMixin, TimestampedMixin, Base):
    """One user message and the agent's work on it, run in its own sandbox.

    Attributes:
        conversation_id: Id of the conversation the turn belongs to.
        status: Where the turn is in its lifecycle.
        prompt: The user's message.
        token_hash: sha256 hex of the bearer token the runner sends; the token
            itself is never stored. None until the turn is launched; replaced on
            every launch. Before the runner checks in, the token is good for that
            alone.
        sandbox_id: Id of the sandbox running the turn, once it has one.
        started_at: When the turn was created.
        finished_at: When it ended as ``completed`` or ``failed``; None while it
            is ``stopping``.
        last_seen_at: When the runner last saved transcript entries; set when it
            checks in, so it is never None for a running turn.
        check_at: When the recovery loop next looks at the turn; None once nothing
            is pending (the turn has finished and its sandbox is gone). Every
            status change sets it in the same transaction.
        deadline_at: When an active turn is stopped whatever else happens: the
            launch budget while ``starting``, the time its runner has to check in
            once launched, then the turn's time limit plus a grace. None for
            turns created before it existed.
        stop_reason: Why a stopping or failed turn stopped (a ``TurnStopReason``
            value).
        result_subtype: Subtype of the SDK's result message, e.g. ``"success"``.
        usage: Token usage reported by the SDK.
    """

    __tablename__ = "turns"
    __table_args__ = (
        # The turn lock: at most one active turn per conversation. Renamed when
        # stopping joined the active statuses: autogenerate doesn't compare an
        # index's predicate, so a new name is what makes it recreate the index.
        Index(
            "uq_turns_one_active_per_conversation",
            "conversation_id",
            unique=True,
            postgresql_where=text(
                "status IN ("
                + ", ".join(f"'{status.value}'" for status in ACTIVE_TURN_STATUSES)
                + ")"
            ),
        ),
        # The recovery loop's queue: only turns with work pending are in it.
        Index(
            "ix_turns_check_at",
            "check_at",
            postgresql_where=text("check_at IS NOT NULL"),
        ),
    )

    conversation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), index=True
    )
    # VARCHAR, not a native enum, so adding a status needs no ALTER TYPE.
    status: Mapped[TurnStatus] = mapped_column(
        Enum(
            TurnStatus,
            native_enum=False,
            length=16,
            values_callable=lambda statuses: [status.value for status in statuses],
        ),
        default=TurnStatus.STARTING,
    )
    prompt: Mapped[str] = mapped_column(Text)
    token_hash: Mapped[str | None] = mapped_column(String(64))
    sandbox_id: Mapped[str | None] = mapped_column(String(64))
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    check_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deadline_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    stop_reason: Mapped[str | None] = mapped_column(Text)
    result_subtype: Mapped[str | None] = mapped_column(Text)
    usage: Mapped[dict[str, Any] | None] = mapped_column(JSONB)

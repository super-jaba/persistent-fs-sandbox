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

    ``starting`` while its sandbox is acquired, ``running`` once the runner is
    being started, then ``completed`` or ``failed``. A conversation has at most one
    turn in ``ACTIVE_TURN_STATUSES``.
    """

    STARTING = "starting"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


class TurnStopReason(StrEnum):
    """Why a turn ended as ``failed``, stored in ``Turn.stop_reason``."""

    TIMEOUT = "timeout"
    LOST = "lost"
    LOG_UNAVAILABLE = "log_unavailable"
    HISTORY_UNAVAILABLE = "history_unavailable"
    ERROR = "error"


ACTIVE_TURN_STATUSES = (TurnStatus.STARTING, TurnStatus.RUNNING)
FINISHED_TURN_STATUSES = (TurnStatus.COMPLETED, TurnStatus.FAILED)


class Turn(IdMixin, TimestampedMixin, Base):
    """One user message and the agent's work on it, run in its own sandbox.

    Attributes:
        conversation_id: Id of the conversation the turn belongs to.
        status: Where the turn is in its lifecycle.
        prompt: The user's message.
        token_hash: sha256 hex of the bearer token the runner sends; the token
            itself is never stored. None until the turn is launched, so nothing can
            act for a ``starting`` turn; replaced on every launch.
        sandbox_id: Id of the sandbox running the turn, once it has one.
        started_at: When the turn was created.
        finished_at: When it ended as ``completed`` or ``failed``.
        last_seen_at: When the runner last saved transcript entries; set when the
            turn starts running, so it is never None for a running turn.
        stop_reason: Why a failed turn stopped (a ``TurnStopReason`` value).
        result_subtype: Subtype of the SDK's result message, e.g. ``"success"``.
        usage: Token usage reported by the SDK.
    """

    __tablename__ = "turns"
    # The turn lock: at most one starting or running turn per conversation.
    __table_args__ = (
        Index(
            "uq_turns_active_conversation",
            "conversation_id",
            unique=True,
            postgresql_where=text(
                "status IN ("
                + ", ".join(f"'{status.value}'" for status in ACTIVE_TURN_STATUSES)
                + ")"
            ),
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
    stop_reason: Mapped[str | None] = mapped_column(Text)
    result_subtype: Mapped[str | None] = mapped_column(Text)
    usage: Mapped[dict[str, Any] | None] = mapped_column(JSONB)

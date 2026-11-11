import uuid
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Enum,
    ForeignKey,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base
from .mixins import IdMixin, TimestampedMixin


class EntryKind(StrEnum):
    """What a transcript entry is, derived at ingest so readers needn't parse it."""

    USER = "user"
    ASSISTANT = "assistant"
    TOOL_RESULT = "tool_result"
    COMPACT_BOUNDARY = "compact_boundary"
    COMPACT_SUMMARY = "compact_summary"
    META = "meta"
    OTHER = "other"


class SessionEntry(IdMixin, TimestampedMixin, Base):
    """One line of a conversation's Claude Code transcript, as the CLI wrote it.

    Exactly one of ``data`` and ``payload_ref`` is set.

    Attributes:
        conversation_id: Id of the conversation the entry belongs to.
        turn_id: Id of the turn that saved it.
        seq: Position in the conversation, assigned at ingest without gaps.
        entry_key: The entry's ``uuid``, or the sha256 of its JSON when it has
            none; saving an entry again with the same key is a no-op.
        kind: What the entry is.
        data: The raw transcript object, when it is small enough to keep inline.
        payload_ref: Path of the object in the transcripts blob container, when it
            is too large to keep inline.
    """

    __tablename__ = "session_entries"
    __table_args__ = (
        # Named here: the naming convention only uses the first column.
        UniqueConstraint(
            "conversation_id",
            "entry_key",
            name="uq_session_entries_conversation_id_entry_key",
        ),
        UniqueConstraint(
            "conversation_id", "seq", name="uq_session_entries_conversation_id_seq"
        ),
        CheckConstraint(
            "(data IS NULL) <> (payload_ref IS NULL)", name="data_or_payload_ref"
        ),
    )

    conversation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE")
    )
    turn_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("turns.id", ondelete="CASCADE"), index=True
    )
    seq: Mapped[int] = mapped_column(BigInteger)
    entry_key: Mapped[str] = mapped_column(Text)
    # VARCHAR, not a native enum, so adding a kind needs no ALTER TYPE.
    kind: Mapped[EntryKind] = mapped_column(
        Enum(
            EntryKind,
            native_enum=False,
            length=32,
            values_callable=lambda kinds: [kind.value for kind in kinds],
        )
    )
    data: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    payload_ref: Mapped[str | None] = mapped_column(Text)

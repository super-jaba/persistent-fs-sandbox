import uuid

from sqlalchemy import ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base
from .mixins import IdMixin, TimestampedMixin


class Conversation(IdMixin, TimestampedMixin, Base):
    """A chat with an agent, working in its own workspace.

    The transcript is stored as ``SessionEntry`` rows; the turns that produced it
    are ``Turn`` rows.

    Attributes:
        owner_id: Id of the user who owns the conversation.
        workspace_id: Id of the conversation's workspace. One workspace per
            conversation for now.
        session_id: Claude session UUID, set by the first transcript ingest; None
            before the first turn saves anything.
    """

    __tablename__ = "conversations"

    owner_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), unique=True
    )
    session_id: Mapped[str | None] = mapped_column(String(36), unique=True)

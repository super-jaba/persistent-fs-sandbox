import uuid

from sqlalchemy import ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base
from .mixins import IdMixin, TimestampedMixin


class Workspace(IdMixin, TimestampedMixin, Base):
    """A user's workspace: a file store and the sandbox that mounts it.

    The blob container and the sandbox volume are named after the id, so only the
    sandbox id is stored.

    Attributes:
        owner_id: Id of the user who owns the workspace.
        sandbox_id: Id of the workspace's sandbox, or None before it is created.
    """

    __tablename__ = "workspaces"

    owner_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    # A cache. The sandbox also carries label workspace=<id.hex>, so it can be
    # found again if this is stale or the write after creating it was lost.
    sandbox_id: Mapped[str | None] = mapped_column(String(64), unique=True)

    @property
    def storage_name(self) -> str:
        """Name of both the blob container and the sandbox volume."""
        # 35 chars, valid for both.
        return f"ws-{self.id.hex}"

    @property
    def sandbox_labels(self) -> dict[str, str]:
        """Labels the workspace's sandbox is created with and found by."""
        return {"workspace": self.id.hex}

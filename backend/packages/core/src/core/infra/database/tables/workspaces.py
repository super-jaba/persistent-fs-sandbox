import uuid
from enum import StrEnum

from sqlalchemy import Enum, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base
from .mixins import IdMixin, TimestampedMixin


class WorkspaceStatus(StrEnum):
    """Lifecycle of a workspace.

    ``deleting`` is committed before any Azure resource is touched, so a deletion
    that fails part-way leaves the workspace hidden and never provisioned again;
    deleting it again finishes the job and sets ``deleted``.
    """

    ACTIVE = "active"
    DELETING = "deleting"
    DELETED = "deleted"


class Workspace(IdMixin, TimestampedMixin, Base):
    """A user's workspace: a file store and the sandbox that mounts it.

    The blob container and the sandbox volume are named after the id, so only the
    sandbox id is stored.

    Attributes:
        owner_id: Id of the user who owns the workspace.
        sandbox_id: Id of the workspace's sandbox, or None before it is created
            and after the workspace is deleted.
        status: Where the workspace is in its lifecycle. Only ``active`` ones are
            shown to users or provisioned.
    """

    __tablename__ = "workspaces"

    owner_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    # A cache. The sandbox also carries label workspace=<id.hex>, so it can be
    # found again if this is stale or the write after creating it was lost.
    sandbox_id: Mapped[str | None] = mapped_column(String(64), unique=True)
    # VARCHAR, not a native enum, so adding a status needs no ALTER TYPE.
    status: Mapped[WorkspaceStatus] = mapped_column(
        Enum(
            WorkspaceStatus,
            native_enum=False,
            length=16,
            values_callable=lambda statuses: [status.value for status in statuses],
        ),
        default=WorkspaceStatus.ACTIVE,
        index=True,
    )

    @property
    def storage_name(self) -> str:
        """Name of both the blob container and the sandbox volume."""
        # 35 chars, valid for both.
        return f"ws-{self.id.hex}"

    @property
    def sandbox_labels(self) -> dict[str, str]:
        """Labels the workspace's sandbox is created with and found by."""
        return {"workspace": self.id.hex}

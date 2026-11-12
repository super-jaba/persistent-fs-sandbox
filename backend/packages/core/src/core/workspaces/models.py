import uuid
from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class WorkspaceSummary:
    """One of a user's workspaces, as a workspace list shows it.

    Attributes:
        id: Id of the workspace.
        conversation_id: Id of the workspace's conversation.
        created_at: When the workspace was created.
    """

    id: uuid.UUID
    conversation_id: uuid.UUID
    created_at: datetime

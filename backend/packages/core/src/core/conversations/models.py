import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from core.infra.database.tables import EntryKind, TurnStatus


@dataclass(frozen=True)
class Message:
    """One transcript entry as the chat UI shows it.

    Attributes:
        seq: Position in the conversation.
        kind: What the entry is.
        turn_id: Id of the turn that saved it.
        turn_status: That turn's current status. A tool call with no result in a
            ``failed`` turn was interrupted.
        created_at: When it was saved.
        data: The raw transcript object; None when ``payload_omitted``.
        payload_omitted: True when the entry was too large to keep in Postgres
            (typically a PDF page or image read) and is left out.
    """

    seq: int
    kind: EntryKind
    turn_id: uuid.UUID
    turn_status: TurnStatus
    created_at: datetime
    data: dict[str, Any] | None
    payload_omitted: bool

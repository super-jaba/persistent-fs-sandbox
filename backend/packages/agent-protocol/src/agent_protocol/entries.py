"""Transcript save points: the runner ships entries, the API acknowledges them."""

import uuid
from typing import Any

from pydantic import Field, NonNegativeInt

from ._base import ProtocolModel

# The runner splits save points into requests of at most this much entry JSON; an
# entry larger than this is sent alone. The API's body limit must allow for that.
MAX_ENTRY_BATCH_BYTES = 8 * 1024 * 1024


class EntryBatch(ProtocolModel):
    """Body of ``POST /internal/turns/{turn_id}/entries``.

    Attributes:
        session_id: Claude session the entries belong to.
        entries: Transcript objects exactly as the CLI wrote them, in file order.
            The API dedupes them, so resending is harmless.
    """

    session_id: uuid.UUID
    entries: list[dict[str, Any]] = Field(min_length=1)


class EntryAck(ProtocolModel):
    """Response to an ``EntryBatch``; sent only once the entries are committed.

    Attributes:
        stored: How many entries were new. Ones already saved are not counted.
    """

    stored: NonNegativeInt

import uuid

import pytest
from pydantic import ValidationError

from agent_protocol import EntryAck, EntryBatch


def test_entry_batch_passes_entries_through_unchanged():
    entries = [
        {
            "type": "assistant",
            "uuid": str(uuid.uuid4()),
            "parentUuid": None,
            "message": {"content": [{"type": "text", "text": "Готово ✓"}]},
        },
        {"type": "system", "subtype": "compact_boundary", "nested": {"a": [1, 2.5]}},
    ]
    batch = EntryBatch(session_id=uuid.uuid4(), entries=entries)

    restored = EntryBatch.model_validate_json(batch.model_dump_json())

    assert restored.entries == entries


def test_entry_batch_rejects_empty_entries():
    with pytest.raises(ValidationError):
        EntryBatch(session_id=uuid.uuid4(), entries=[])


def test_entry_ack_rejects_negative_count():
    with pytest.raises(ValidationError):
        EntryAck(stored=-1)

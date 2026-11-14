import uuid

import pytest
from pydantic import ValidationError

from agent_protocol import (
    TURN_ENTRIES,
    TURN_HEARTBEAT,
    TURN_START,
    EventBatch,
    Gap,
    LivenessEvent,
    TextDelta,
    ToolInputDelta,
    ToolResult,
    ToolStart,
    TurnStatusEvent,
)


def test_event_batch_parses_every_event_type():
    events = [
        TextDelta(seq=0, text="Reading "),
        ToolStart(seq=1, tool_use_id="toolu_1", name="Bash"),
        ToolInputDelta(seq=2, tool_use_id="toolu_1", partial_json='{"comm'),
        ToolResult(seq=3, tool_use_id="toolu_1", content="ok", truncated=True),
        Gap(seq=4, dropped=12),
        TurnStatusEvent(seq=5, status="completed"),
        TurnStatusEvent(seq=0, status="stopping"),
        LivenessEvent(seq=0, responsive=False),
    ]

    restored = EventBatch.model_validate_json(
        EventBatch(events=events).model_dump_json()
    )

    assert restored.events == events


def test_event_batch_rejects_unknown_type():
    with pytest.raises(ValidationError):
        EventBatch.model_validate({"events": [{"seq": 0, "type": "thinking"}]})


def test_event_batch_rejects_empty_events():
    with pytest.raises(ValidationError):
        EventBatch(events=[])


def test_route_templates_format():
    turn_id = uuid.uuid4()

    assert TURN_ENTRIES.format(turn_id=turn_id) == f"/internal/turns/{turn_id}/entries"
    assert (
        TURN_HEARTBEAT.format(turn_id=turn_id) == f"/internal/turns/{turn_id}/heartbeat"
    )
    assert TURN_START.format(turn_id=turn_id) == f"/internal/turns/{turn_id}/start"

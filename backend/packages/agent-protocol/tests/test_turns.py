import json
import uuid

import pytest
from pydantic import ValidationError

from agent_protocol import StopReason, TurnOutcome, TurnResult, TurnSpec


def _spec_data(**overrides):
    data = {
        "turn_id": str(uuid.uuid4()),
        "conversation_id": str(uuid.uuid4()),
        "prompt": "Build a workbook from uploads/spec.pdf",
        "session_id": None,
        "api_base_url": "https://api.example.com",
        "token": "s3cret-token",
        "max_turns": 50,
        "timeout_s": 1800,
    }
    return data | overrides


def test_turn_spec_round_trips_with_real_token():
    spec = TurnSpec.model_validate(_spec_data())

    dumped = spec.model_dump_json()

    assert json.loads(dumped)["token"] == "s3cret-token"
    assert TurnSpec.model_validate_json(dumped) == spec
    assert spec.model == "claude-haiku-5-5"


def test_turn_spec_hides_token_in_repr():
    spec = TurnSpec.model_validate(_spec_data())

    assert "s3cret-token" not in repr(spec)
    assert "s3cret-token" not in str(spec.model_dump())


def test_turn_spec_rejects_invalid_session_id():
    with pytest.raises(ValidationError):
        TurnSpec.model_validate(_spec_data(session_id="not-a-uuid"))


def test_turn_spec_ignores_unknown_fields():
    spec = TurnSpec.model_validate(_spec_data(added_later=True))

    assert "added_later" not in spec.model_dump()


def test_turn_spec_rejects_empty_prompt():
    with pytest.raises(ValidationError):
        TurnSpec.model_validate(_spec_data(prompt=""))


def test_turn_result_accepts_matching_stop_reason():
    TurnResult(
        status=TurnOutcome.COMPLETED,
        session_id=uuid.uuid4(),
        result_subtype="success",
        usage={"input_tokens": 1200, "output_tokens": 340},
    )
    TurnResult(status=TurnOutcome.FAILED, stop_reason=StopReason.LOG_UNAVAILABLE)


@pytest.mark.parametrize(
    ("status", "stop_reason"),
    [(TurnOutcome.FAILED, None), (TurnOutcome.COMPLETED, StopReason.ERROR)],
)
def test_turn_result_rejects_mismatched_stop_reason(status, stop_reason):
    with pytest.raises(ValidationError):
        TurnResult(status=status, stop_reason=stop_reason)

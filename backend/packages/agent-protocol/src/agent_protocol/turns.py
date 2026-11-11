"""A turn's start (``turn.json``) and end (the ``complete`` call)."""

import uuid
from enum import StrEnum
from typing import Self

from pydantic import (
    Field,
    HttpUrl,
    PositiveInt,
    SecretStr,
    field_serializer,
    model_validator,
)

from ._base import ProtocolModel

DEFAULT_MODEL = "claude-haiku-5-5"


class TurnSpec(ProtocolModel):
    """Everything the runner needs to run one turn, written by the API to
    ``turn.json`` on the sandbox's local disk.

    The token is a ``SecretStr`` so it stays out of reprs and logs, but
    ``model_dump_json`` writes its real value, as the runner needs it.

    Attributes:
        turn_id: Id of the turn to run.
        conversation_id: Id of the conversation the turn belongs to.
        prompt: The user's message.
        session_id: Claude session to resume; None on the conversation's first turn.
        api_base_url: Base URL of the API's ``/internal`` routes.
        token: Per-turn bearer token for the ``/internal`` calls.
        model: Claude model id.
        max_turns: Most agent loop iterations the SDK may run.
        timeout_s: Wall-clock limit for the whole turn, in seconds.

    Example::

        # API, when launching a turn
        spec = TurnSpec(turn_id=turn.id, conversation_id=conversation.id, ...)
        await sandboxes.write_file(sandbox_id, path, spec.model_dump_json())

        # Runner
        spec = TurnSpec.model_validate_json(Path(argv[1]).read_bytes())
    """

    turn_id: uuid.UUID
    conversation_id: uuid.UUID
    prompt: str = Field(min_length=1)
    session_id: uuid.UUID | None
    api_base_url: HttpUrl
    token: SecretStr
    model: str = DEFAULT_MODEL
    max_turns: PositiveInt
    timeout_s: PositiveInt

    @field_serializer("token", when_used="json")
    def _reveal_token(self, token: SecretStr) -> str:
        return token.get_secret_value()


class TurnOutcome(StrEnum):
    """How a turn ended, as the runner reports it."""

    COMPLETED = "completed"
    FAILED = "failed"


class StopReason(StrEnum):
    """Why the runner ended a turn as ``failed``.

    ``history_unavailable``: ``load()`` failed, so the agent never started.
    ``log_unavailable``: a save point couldn't be saved, so the agent was stopped.
    ``timeout``: the turn ran past ``TurnSpec.timeout_s``.
    ``error``: anything else; details are in the runner's log.
    """

    HISTORY_UNAVAILABLE = "history_unavailable"
    LOG_UNAVAILABLE = "log_unavailable"
    TIMEOUT = "timeout"
    ERROR = "error"


class TurnResult(ProtocolModel):
    """Body of ``POST /internal/turns/{turn_id}/complete``.

    Attributes:
        outcome: Whether the turn completed or failed.
        session_id: Claude session id, if the runner got that far.
        reason: Why the turn failed; set exactly when ``outcome`` is ``failed``.
    """

    outcome: TurnOutcome
    session_id: uuid.UUID | None = None
    reason: StopReason | None = None

    @model_validator(mode="after")
    def _reason_matches_outcome(self) -> Self:
        if (self.outcome is TurnOutcome.FAILED) != (self.reason is not None):
            raise ValueError("reason is required for failed turns and only for them")
        return self

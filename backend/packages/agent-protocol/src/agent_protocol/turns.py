"""A turn's start (``turn.json``) and end (the ``complete`` call)."""

import uuid
from enum import StrEnum
from typing import Any, Self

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
    """How a turn ended, as the runner reports it.

    The values are core's finished ``TurnStatus`` values.
    """

    COMPLETED = "completed"
    FAILED = "failed"


class StopReason(StrEnum):
    """Why the runner ended a turn as ``failed``.

    The values are core's ``TurnStopReason`` values the runner can report; ``lost``
    and ``cancelled`` are left out, since only the API decides a runner is lost or
    a turn is cancelled.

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

    The fields match the arguments of core's ``complete_turn``.

    Attributes:
        status: Whether the turn completed or failed.
        session_id: Claude session id, if the runner got that far.
        stop_reason: Why the turn failed; set exactly when ``status`` is
            ``failed``.
        result_subtype: Subtype of the SDK's result message, e.g. ``"success"``;
            None if the agent never produced one.
        usage: Token usage from the SDK's result message, as reported.
    """

    status: TurnOutcome
    session_id: uuid.UUID | None = None
    stop_reason: StopReason | None = None
    result_subtype: str | None = None
    usage: dict[str, Any] | None = None

    @model_validator(mode="after")
    def _stop_reason_matches_status(self) -> Self:
        if (self.status is TurnOutcome.FAILED) != (self.stop_reason is not None):
            raise ValueError(
                "stop_reason is required for failed turns and only for them"
            )
        return self

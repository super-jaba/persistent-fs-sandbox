import uuid
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field

from core.conversations import TurnNotFoundError, get_turn

from api.auth.dependencies import CurrentUser
from api.dependencies import SessionDep
from api.responses import UNAUTHORIZED_RESPONSE, ValidationErrorResponse, error_response

router = APIRouter(prefix="/turns", tags=["turns"])


class TurnResponse(BaseModel):
    """One message sent to a conversation and the agent's work on it."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID = Field(
        description="Unique identifier of the turn.",
        examples=["0196f7a2-5c1e-7b3a-9d4f-2a6b8c0e1f35"],
    )
    conversation_id: uuid.UUID = Field(
        description="Conversation the turn belongs to.",
        examples=["0196f7a1-0b2c-7d4e-8f6a-1b3c5d7e9f02"],
    )
    status: Literal["starting", "running", "completed", "failed"] = Field(
        description="`starting` until the agent has been set up, `running` while "
        "it works, then `completed` or `failed`. A conversation has at most one "
        "`starting` or `running` turn.",
        examples=["running"],
    )
    prompt: str = Field(
        description="The message the user sent.",
        examples=["Add a 'Total' column to report.xlsx."],
    )
    stop_reason: str | None = Field(
        description="Why a failed turn stopped; null otherwise. `timeout`: it ran "
        "past the time limit. `lost`: the agent stopped responding. "
        "`log_unavailable`: its progress couldn't be saved, so it was stopped. "
        "`history_unavailable`: the earlier conversation couldn't be loaded, so it "
        "never started. `error`: anything else.",
        examples=[None],
    )
    result_subtype: str | None = Field(
        description="How the agent finished, e.g. `success`, or "
        "`error_max_turns` when it ran out of steps; null if it never finished.",
        examples=["success"],
    )
    usage: dict[str, Any] | None = Field(
        description="Model token usage of the turn, as reported when it finished; "
        "null before that.",
        examples=[{"input_tokens": 1520, "output_tokens": 830}],
    )
    started_at: datetime = Field(
        description="When the message was sent, as an ISO 8601 timestamp with a "
        "UTC offset.",
        examples=["2026-11-10T17:08:00Z"],
    )
    finished_at: datetime | None = Field(
        description="When the turn completed or failed, as an ISO 8601 timestamp "
        "with a UTC offset; null while it is in progress.",
        examples=["2026-11-10T17:09:12Z"],
    )


@router.get(
    "/{turn_id}",
    summary="Get a turn",
    response_description="The turn's current status and, once it has finished, "
    "its result.",
    responses={
        status.HTTP_401_UNAUTHORIZED: UNAUTHORIZED_RESPONSE,
        status.HTTP_404_NOT_FOUND: error_response(
            "The turn doesn't exist or belongs to another user's conversation.",
            examples={
                "Turn not found": "Turn 0196f7a2-5c1e-7b3a-9d4f-2a6b8c0e1f35 not found."
            },
        ),
        status.HTTP_422_UNPROCESSABLE_CONTENT: error_response(
            "The turn id is malformed.",
            model=ValidationErrorResponse,
            examples={
                "Malformed id": [
                    {
                        "type": "uuid_parsing",
                        "loc": ["path", "turn_id"],
                        "msg": "Input should be a valid UUID",
                    }
                ]
            },
        ),
    },
)
async def get_turn_route(
    turn_id: uuid.UUID, user: CurrentUser, session: SessionDep
) -> TurnResponse:
    """Get a turn of one of the current user's conversations.

    Poll this to follow a turn when the live event stream isn't available. Once
    `status` is `completed` or `failed`, list the conversation's messages to see
    what the agent did.

    Requires an access token, sent as `Authorization: Bearer <access_token>`.
    """
    try:
        turn = await get_turn(session, turn_id=turn_id, user_id=user.id)
    except TurnNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc
    return TurnResponse.model_validate(turn)

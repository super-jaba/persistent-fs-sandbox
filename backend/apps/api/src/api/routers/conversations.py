import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, Field

from core.conversations import (
    MAX_PROMPT_LENGTH,
    ConversationNotFoundError,
    InvalidPromptError,
    TurnInProgressError,
    create_conversation,
    get_active_turn,
    get_conversation,
    list_messages,
    request_prewarm,
    start_turn,
)
from core.streams import ring_launch

from api.auth.dependencies import CurrentUser
from api.dependencies import AzureDep, LaunchConfigDep, RedisDep, SessionDep
from api.responses import (
    UNAUTHORIZED_RESPONSE,
    ErrorResponse,
    ValidationErrorResponse,
    error_response,
)

from .turns import TurnResponse

router = APIRouter(prefix="/conversations", tags=["conversations"])

# Most messages one request returns.
_MAX_MESSAGES_LIMIT = 500
_NOT_FOUND = error_response(
    "The conversation doesn't exist, belongs to another user, or its workspace "
    "has been deleted.",
    examples={
        "Conversation not found": "Conversation "
        "0196f7a1-0b2c-7d4e-8f6a-1b3c5d7e9f02 not found."
    },
)
_MALFORMED_ID_DETAIL = [
    {
        "type": "uuid_parsing",
        "loc": ["path", "conversation_id"],
        "msg": "Input should be a valid UUID",
    }
]


class ConversationResponse(BaseModel):
    """A chat with the agent, working in its own workspace."""

    id: uuid.UUID = Field(
        description="Unique identifier of the conversation.",
        examples=["0196f7a1-0b2c-7d4e-8f6a-1b3c5d7e9f02"],
    )
    workspace_id: uuid.UUID = Field(
        description="The conversation's workspace: the files the agent works on. "
        "Use it with the workspace file routes.",
        examples=["0196f7a1-0b2a-7c1d-9e3f-5a7b9c1d3e5f"],
    )
    created_at: datetime = Field(
        description="When the conversation was created, as an ISO 8601 timestamp "
        "with a UTC offset.",
        examples=["2026-11-10T17:08:00Z"],
    )
    active_turn: TurnResponse | None = Field(
        description="The turn in progress (`starting`, `running` or `stopping`); "
        "null when the conversation is ready for a new message."
    )


class TurnRequest(BaseModel):
    """A message for the agent."""

    prompt: str = Field(
        description="The message. Must not be blank; at most "
        f"{MAX_PROMPT_LENGTH:,} characters. Refer to workspace files by their "
        "path, e.g. `uploads/report.pdf`.",
        examples=["Build a workbook from uploads/report.pdf with one row per table."],
    )


class MessageResponse(BaseModel):
    """One entry of a conversation's history."""

    seq: int = Field(
        description="Position in the conversation, increasing from 1. Pass the "
        "last one you have as `after_seq` to get the next page.",
        examples=[42],
    )
    kind: Literal[
        "user", "assistant", "tool_result", "compact_boundary", "compact_summary"
    ] = Field(
        description="`user`: a user message. `assistant`: a message from the "
        "agent, with text and tool calls. `tool_result`: the output of a tool "
        "call. `compact_boundary`: the agent's context was compacted here; "
        "earlier entries are no longer in its memory. `compact_summary`: the "
        "summary it continues from after a `compact_boundary`.",
        examples=["assistant"],
    )
    turn_id: uuid.UUID = Field(
        description="Turn the entry was recorded in.",
        examples=["0196f7a2-5c1e-7b3a-9d4f-2a6b8c0e1f35"],
    )
    turn_status: Literal["starting", "running", "stopping", "completed", "failed"] = (
        Field(
            description="Current status of that turn, as in **Get a turn**. A tool "
            "call with no result in a `failed` turn was interrupted: it may not "
            "have run, may have partly run, or may have finished.",
            examples=["completed"],
        )
    )
    created_at: datetime = Field(
        description="When the entry was saved, as an ISO 8601 timestamp with a "
        "UTC offset.",
        examples=["2026-11-10T17:08:05Z"],
    )
    data: dict[str, Any] | None = Field(
        description="The entry as the agent recorded it. Its `message` field "
        "holds the role and content blocks. Null when `payload_omitted` is true.",
        examples=[
            {
                "type": "assistant",
                "message": {
                    "role": "assistant",
                    "content": [{"type": "text", "text": "Done."}],
                },
            }
        ],
    )
    payload_omitted: bool = Field(
        description="True when the entry is too large to return here, typically a "
        "document page or image the agent read; `data` is then null.",
        examples=[False],
    )


def _http(exc: Exception) -> HTTPException:
    match exc:
        case ConversationNotFoundError():
            return HTTPException(status.HTTP_404_NOT_FOUND, str(exc))
        case TurnInProgressError():
            return HTTPException(status.HTTP_409_CONFLICT, str(exc))
        case InvalidPromptError():
            return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc))
    raise TypeError(f"No status for {type(exc).__name__}") from exc


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    summary="Create a conversation",
    response_description="The new conversation, with its empty workspace.",
    responses={status.HTTP_401_UNAUTHORIZED: UNAUTHORIZED_RESPONSE},
)
async def create_conversation_route(
    user: CurrentUser, session: SessionDep, azure: AzureDep
) -> ConversationResponse:
    """Start a new conversation for the current user, with its own workspace.

    The workspace is ready at once, so files can be uploaded before the first
    message. Each conversation has exactly one workspace and no other
    conversation uses it.

    Requires an access token, sent as `Authorization: Bearer <access_token>`.
    """
    conversation = await create_conversation(session, azure, owner_id=user.id)
    return ConversationResponse(
        id=conversation.id,
        workspace_id=conversation.workspace_id,
        created_at=conversation.created_at,
        active_turn=None,
    )


@router.get(
    "/{conversation_id}",
    summary="Get a conversation",
    response_description="The conversation and its turn in progress, if any.",
    responses={
        status.HTTP_401_UNAUTHORIZED: UNAUTHORIZED_RESPONSE,
        status.HTTP_404_NOT_FOUND: _NOT_FOUND,
        status.HTTP_422_UNPROCESSABLE_CONTENT: error_response(
            "The conversation id is malformed.",
            model=ValidationErrorResponse,
            examples={"Malformed id": _MALFORMED_ID_DETAIL},
        ),
    },
)
async def get_conversation_route(
    conversation_id: uuid.UUID, user: CurrentUser, session: SessionDep
) -> ConversationResponse:
    """Get one of the current user's conversations.

    Use `active_turn` to reconnect to a turn still in progress, e.g. after a page
    reload.

    Requires an access token, sent as `Authorization: Bearer <access_token>`.
    """
    try:
        conversation = await get_conversation(
            session, conversation_id=conversation_id, user_id=user.id
        )
    except ConversationNotFoundError as exc:
        raise _http(exc) from exc
    turn = await get_active_turn(session, conversation_id=conversation.id)
    return ConversationResponse(
        id=conversation.id,
        workspace_id=conversation.workspace_id,
        created_at=conversation.created_at,
        active_turn=TurnResponse.model_validate(turn) if turn else None,
    )


@router.post(
    "/{conversation_id}/turns",
    status_code=status.HTTP_202_ACCEPTED,
    summary="Send a message",
    response_description="The message was accepted; the turn the agent will work "
    "on it in.",
    responses={
        status.HTTP_401_UNAUTHORIZED: UNAUTHORIZED_RESPONSE,
        status.HTTP_404_NOT_FOUND: _NOT_FOUND,
        status.HTTP_409_CONFLICT: error_response(
            "The conversation already has a turn in progress. Wait for it to "
            "finish, then send the message again.",
            examples={
                "Turn in progress": "Conversation "
                "0196f7a1-0b2c-7d4e-8f6a-1b3c5d7e9f02 already has a turn in "
                "progress."
            },
        ),
        status.HTTP_422_UNPROCESSABLE_CONTENT: error_response(
            "The prompt is blank or too long (`detail` is a message), or the "
            "conversation id or body is malformed (`detail` is a list of "
            "problems).",
            model=ErrorResponse | ValidationErrorResponse,
            examples={
                "Blank prompt": "Prompt must not be empty.",
                "Prompt too long": "Prompt must be at most "
                f"{MAX_PROMPT_LENGTH} characters.",
                "Missing field": [
                    {
                        "type": "missing",
                        "loc": ["body", "prompt"],
                        "msg": "Field required",
                    }
                ],
            },
        ),
    },
)
async def send_message_route(
    conversation_id: uuid.UUID,
    body: TurnRequest,
    user: CurrentUser,
    session: SessionDep,
    redis: RedisDep,
) -> TurnResponse:
    """Send a message to the agent in one of the current user's conversations.

    The agent works on it in a new turn, which starts as `starting`. Follow it
    with **Get a turn** (or the conversation's `active_turn`); when it has
    finished, list the conversation's messages. A conversation runs one turn at a
    time.

    Requires an access token, sent as `Authorization: Bearer <access_token>`.
    """
    try:
        turn = await start_turn(
            session,
            conversation_id=conversation_id,
            user_id=user.id,
            prompt=body.prompt,
        )
    except (
        InvalidPromptError,
        ConversationNotFoundError,
        TurnInProgressError,
    ) as exc:
        raise _http(exc) from exc
    await ring_launch(redis, turn.id)
    return TurnResponse.model_validate(turn)


@router.post(
    "/{conversation_id}/prewarm",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Get ready for a message",
    response_description="The hint was taken; there is nothing to return.",
    responses={
        status.HTTP_401_UNAUTHORIZED: UNAUTHORIZED_RESPONSE,
        status.HTTP_404_NOT_FOUND: _NOT_FOUND,
        status.HTTP_422_UNPROCESSABLE_CONTENT: error_response(
            "The conversation id is malformed.",
            model=ValidationErrorResponse,
            examples={"Malformed id": _MALFORMED_ID_DETAIL},
        ),
    },
)
async def prewarm_conversation_route(
    conversation_id: uuid.UUID,
    user: CurrentUser,
    session: SessionDep,
    redis: RedisDep,
    launch_config: LaunchConfigDep,
) -> None:
    """Tell the agent a message is coming, so it starts working on it sooner.

    Call it when the user starts typing a message. It is only a hint: sending the
    message works the same without it, just starts a few seconds later. It is
    safe to call repeatedly; every 30 seconds or so while the user types is
    enough.
    While a turn is in progress it does nothing, and the readiness lapses after
    a few minutes without a message.

    Requires an access token, sent as `Authorization: Bearer <access_token>`.
    """
    try:
        if launch_config is None:
            # Turns can't run here: only check the conversation.
            await get_conversation(
                session, conversation_id=conversation_id, user_id=user.id
            )
            return
        prewarm = await request_prewarm(
            session, conversation_id=conversation_id, user_id=user.id
        )
    except ConversationNotFoundError as exc:
        raise _http(exc) from exc
    if prewarm is not None:
        # Rung with the turn id it reserved: any ring wakes a loop.
        await ring_launch(redis, prewarm.turn_id)


@router.get(
    "/{conversation_id}/messages",
    summary="List messages",
    response_description="The conversation's history after `after_seq`, oldest first.",
    responses={
        status.HTTP_401_UNAUTHORIZED: UNAUTHORIZED_RESPONSE,
        status.HTTP_404_NOT_FOUND: _NOT_FOUND,
        status.HTTP_422_UNPROCESSABLE_CONTENT: error_response(
            "The conversation id is malformed, or `after_seq` or `limit` is out of "
            "range.",
            model=ValidationErrorResponse,
            examples={
                "Malformed id": _MALFORMED_ID_DETAIL,
                "Limit out of range": [
                    {
                        "type": "less_than_equal",
                        "loc": ["query", "limit"],
                        "msg": "Input should be less than or equal to 500",
                    }
                ],
            },
        ),
    },
)
async def list_messages_route(
    conversation_id: uuid.UUID,
    user: CurrentUser,
    session: SessionDep,
    after_seq: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=_MAX_MESSAGES_LIMIT)] = _MAX_MESSAGES_LIMIT,
) -> list[MessageResponse]:
    """List the saved history of one of the current user's conversations.

    - **after_seq**: return entries after this `seq`; 0 (the default) starts at
      the beginning.
    - **limit**: at most this many entries, 1-500 (default 500). Fewer than
      `limit` means there are no more for now.

    The history includes everything from earlier turns and what the current turn
    has saved so far. Entries from before a `compact_boundary` are included, so
    the full conversation can be shown.

    Requires an access token, sent as `Authorization: Bearer <access_token>`.
    """
    try:
        messages = await list_messages(
            session,
            conversation_id=conversation_id,
            user_id=user.id,
            after_seq=after_seq,
            limit=limit,
        )
    except ConversationNotFoundError as exc:
        raise _http(exc) from exc
    return [
        MessageResponse.model_validate(message, from_attributes=True)
        for message in messages
    ]

import uuid
from datetime import datetime

from fastapi import APIRouter, status
from pydantic import BaseModel, ConfigDict, Field

from api.auth.dependencies import CurrentUser
from api.responses import UNAUTHORIZED_HEADERS, error_response

router = APIRouter(tags=["users"])


class UserResponse(BaseModel):
    """A user account."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID = Field(
        description="Unique identifier of the user.",
        examples=["0f8fad5b-d9cb-469f-a165-70867728950e"],
    )
    username: str = Field(
        description="Username, in lower case.",
        examples=["jane.doe"],
    )
    created_at: datetime = Field(
        description="When the account was created, as an ISO 8601 timestamp with "
        "a UTC offset.",
        examples=["2026-11-10T17:08:00Z"],
    )


@router.get(
    "/me",
    summary="Get the current user",
    response_description="The authenticated user's account.",
    responses={
        status.HTTP_401_UNAUTHORIZED: error_response(
            "The access token is missing, invalid or expired, or its account no "
            "longer exists. Sign in again to get a new token.",
            examples={
                "Missing token": "Not authenticated",
                "Invalid or expired token": "Invalid or expired token.",
            },
            headers=UNAUTHORIZED_HEADERS,
        ),
    },
)
async def me(user: CurrentUser) -> UserResponse:
    """Return the account of the user the access token belongs to.

    Requires an access token from **Sign up** or **Sign in**, sent as
    `Authorization: Bearer <access_token>`.
    """
    return UserResponse.model_validate(user)

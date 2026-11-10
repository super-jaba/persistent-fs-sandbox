import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import OAuth2PasswordRequestForm
from pydantic import BaseModel, Field

from core.users import (
    InvalidPasswordError,
    InvalidUsernameError,
    UsernameTakenError,
    create_user,
    get_user_by_username,
    hash_password,
    verify_password,
)

from api.auth.dependencies import TokenCodecDep, unauthorized
from api.auth.tokens import TokenCodec
from api.dependencies import SessionDep
from api.responses import (
    MISSING_FIELD_DETAIL,
    UNAUTHORIZED_HEADERS,
    ErrorResponse,
    ValidationErrorResponse,
    error_response,
)

router = APIRouter(prefix="/auth", tags=["auth"])

# Verified against when the username doesn't exist, so sign-in takes as long as
# for an existing user and timing doesn't reveal which usernames are registered.
_DUMMY_PASSWORD_HASH = hash_password("dummy-password-for-timing")

CredentialsForm = Annotated[OAuth2PasswordRequestForm, Depends()]


class TokenResponse(BaseModel):
    """An access token for calling endpoints that require authentication."""

    access_token: str = Field(
        description="Token to send as `Authorization: Bearer <access_token>`.",
        examples=["eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.e30.signature"],
    )
    token_type: Literal["bearer"] = Field(
        default="bearer", description="Always `bearer`."
    )
    expires_in: int = Field(
        description="Seconds until the token stops being accepted. Sign in again "
        "to get a new one.",
        examples=[3600],
    )


def _token_response(codec: TokenCodec, user_id: uuid.UUID) -> TokenResponse:
    access = codec.issue(user_id)
    return TokenResponse(
        access_token=access.token, expires_in=int(codec.ttl.total_seconds())
    )


@router.post(
    "/sign-up",
    status_code=status.HTTP_201_CREATED,
    summary="Sign up",
    response_description="The account was created; an access token for it.",
    responses={
        status.HTTP_409_CONFLICT: error_response(
            "An account with this username already exists.",
            examples={"Username taken": "Username 'jane.doe' is already taken."},
        ),
        status.HTTP_422_UNPROCESSABLE_CONTENT: error_response(
            "The username or password doesn't meet the requirements (`detail` is a "
            "message), or a form field is missing or malformed (`detail` is a list "
            "of problems).",
            model=ErrorResponse | ValidationErrorResponse,
            examples={
                "Invalid username": "Username must be 3-32 characters of letters, "
                "digits, '_', '.' or '-'.",
                "Invalid password": "Password must be 8-128 characters.",
                "Missing field": MISSING_FIELD_DETAIL,
            },
        ),
    },
)
async def sign_up(
    form: CredentialsForm, session: SessionDep, codec: TokenCodecDep
) -> TokenResponse:
    """Create an account and return an access token for it, so the new user is
    signed in right away.

    Send `username` and `password` as a form (`application/x-www-form-urlencoded`).

    - **username**: 3-32 characters of letters, digits, `_`, `.` or `-`.
      Case-insensitive and stored in lower case; surrounding whitespace is ignored.
    - **password**: 8-128 characters.
    """
    try:
        user = await create_user(session, form.username, form.password)
    except UsernameTakenError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    except (InvalidUsernameError, InvalidPasswordError) as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    return _token_response(codec, user.id)


@router.post(
    "/sign-in",
    summary="Sign in",
    response_description="The credentials are valid; a new access token.",
    responses={
        status.HTTP_401_UNAUTHORIZED: error_response(
            "The username or password is incorrect.",
            examples={"Wrong credentials": "Incorrect username or password."},
            headers=UNAUTHORIZED_HEADERS,
        ),
        status.HTTP_422_UNPROCESSABLE_CONTENT: error_response(
            "A form field is missing or malformed.",
            model=ValidationErrorResponse,
            examples={"Missing field": MISSING_FIELD_DETAIL},
        ),
    },
)
async def sign_in(
    form: CredentialsForm, session: SessionDep, codec: TokenCodecDep
) -> TokenResponse:
    """Exchange a username and password for an access token.

    Send `username` and `password` as a form (`application/x-www-form-urlencoded`).
    The username is case-insensitive. The response doesn't reveal whether the
    username or the password was wrong.
    """
    user = await get_user_by_username(session, form.username)
    password_hash = user.password_hash if user else _DUMMY_PASSWORD_HASH
    if not verify_password(form.password, password_hash) or user is None:
        raise unauthorized("Incorrect username or password.")
    return _token_response(codec, user.id)

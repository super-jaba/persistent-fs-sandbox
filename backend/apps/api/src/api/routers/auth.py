import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import OAuth2PasswordRequestForm
from pydantic import BaseModel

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

router = APIRouter(prefix="/auth", tags=["auth"])

# Verified against when the username doesn't exist, so sign-in takes as long as
# for an existing user and timing doesn't reveal which usernames are registered.
_DUMMY_PASSWORD_HASH = hash_password("dummy-password-for-timing")

CredentialsForm = Annotated[OAuth2PasswordRequestForm, Depends()]


class TokenResponse(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int


def _token_response(codec: TokenCodec, user_id: uuid.UUID) -> TokenResponse:
    access = codec.issue(user_id)
    return TokenResponse(
        access_token=access.token, expires_in=int(codec.ttl.total_seconds())
    )


@router.post("/sign-up", status_code=status.HTTP_201_CREATED)
async def sign_up(
    form: CredentialsForm, session: SessionDep, codec: TokenCodecDep
) -> TokenResponse:
    """Create an account and return an access token for it."""
    try:
        user = await create_user(session, form.username, form.password)
    except UsernameTakenError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    except (InvalidUsernameError, InvalidPasswordError) as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    return _token_response(codec, user.id)


@router.post("/sign-in")
async def sign_in(
    form: CredentialsForm, session: SessionDep, codec: TokenCodecDep
) -> TokenResponse:
    """Exchange a username and password for an access token."""
    user = await get_user_by_username(session, form.username)
    password_hash = user.password_hash if user else _DUMMY_PASSWORD_HASH
    if not verify_password(form.password, password_hash) or user is None:
        raise unauthorized("Incorrect username or password.")
    return _token_response(codec, user.id)

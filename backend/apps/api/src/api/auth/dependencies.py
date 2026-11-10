from datetime import timedelta
from typing import Annotated

from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer

from core.infra.database.tables import User
from core.users import get_user

from api.dependencies import SessionDep
from api.settings import Settings, get_settings

from .tokens import InvalidTokenError, TokenCodec

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/auth/sign-in")


def get_token_codec(settings: Annotated[Settings, Depends(get_settings)]) -> TokenCodec:
    """Build the access token codec from the API settings.

    Args:
        settings: API settings holding the JWT secret and lifetime.

    Returns:
        A codec signing with ``settings.jwt_secret``.
    """
    return TokenCodec(
        secret=settings.jwt_secret.get_secret_value(),
        ttl=timedelta(minutes=settings.jwt_ttl_minutes),
    )


TokenCodecDep = Annotated[TokenCodec, Depends(get_token_codec)]


def unauthorized(detail: str) -> HTTPException:
    """Build a 401 response that asks for a bearer token.

    Args:
        detail: Message for the response body.

    Returns:
        The exception to raise.
    """
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


async def get_current_user(
    token: Annotated[str, Depends(oauth2_scheme)],
    session: SessionDep,
    codec: TokenCodecDep,
) -> User:
    """Resolve the user making the request from its bearer token.

    Args:
        token: Access token from the ``Authorization: Bearer`` header.
        session: Session to load the user with.
        codec: Codec that verifies the token.

    Returns:
        The authenticated user.

    Raises:
        HTTPException: 401 if the token is missing, invalid or expired, or its user
            no longer exists.
    """
    try:
        user_id = codec.decode(token)
    except InvalidTokenError as exc:
        raise unauthorized("Invalid or expired token.") from exc
    user = await get_user(session, user_id)
    if user is None:
        raise unauthorized("Invalid or expired token.")
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]

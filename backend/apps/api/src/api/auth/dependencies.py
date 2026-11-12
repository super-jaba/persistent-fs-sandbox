from datetime import timedelta
from typing import Annotated

from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.ext.asyncio import AsyncSession

from core.infra.database.tables import User
from core.users import get_user

from api.dependencies import SessionDep, ShortSessionDep
from api.settings import Settings, get_settings

from .tokens import InvalidTokenError, TokenCodec

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/auth/sign-in")


def get_token_codec(settings: Annotated[Settings, Depends(get_settings)]) -> TokenCodec:
    """Build the access token codec from the API settings.

    Args:
        settings: API settings holding the JWT secret and lifetime.

    Returns:
        A codec signing with ``settings.JWT_SECRET``.
    """
    return TokenCodec(
        secret=settings.JWT_SECRET.get_secret_value(),
        ttl=timedelta(minutes=settings.JWT_TTL_MINUTES),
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
    return await _authenticate(token, session, codec)


async def get_streaming_user(
    token: Annotated[str, Depends(oauth2_scheme)],
    session: ShortSessionDep,
    codec: TokenCodecDep,
) -> User:
    """Resolve the user like ``get_current_user``, for streaming responses.

    The session is closed when the route function returns, so a long-lived stream
    doesn't hold a database connection while it is sent.

    Args:
        token: Access token from the ``Authorization: Bearer`` header.
        session: Short-lived session to load the user with.
        codec: Codec that verifies the token.

    Returns:
        The authenticated user.

    Raises:
        HTTPException: 401 if the token is missing, invalid or expired, or its user
            no longer exists.
    """
    return await _authenticate(token, session, codec)


async def _authenticate(token: str, session: AsyncSession, codec: TokenCodec) -> User:
    try:
        user_id = codec.decode(token)
    except InvalidTokenError as exc:
        raise unauthorized("Invalid or expired token.") from exc
    user = await get_user(session, user_id)
    if user is None:
        raise unauthorized("Invalid or expired token.")
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]
# For streaming routes: doesn't hold a database connection while the body streams.
StreamingUser = Annotated[User, Depends(get_streaming_user)]

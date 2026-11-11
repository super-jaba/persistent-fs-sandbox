"""Authentication of the ``/internal`` calls a turn's runner makes."""

import hmac
from typing import Annotated

from fastapi import Depends, Header, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from api.settings import Settings, get_settings

from .dependencies import unauthorized

# auto_error=False, so a missing header gets the same 401 as the other checks.
_bearer = HTTPBearer(auto_error=False)


def require_sandbox_auth(
    settings: Annotated[Settings, Depends(get_settings)],
    x_sandbox_auth: Annotated[str | None, Header()] = None,
) -> None:
    """Check that a request came through the sandbox egress proxy.

    The proxy adds ``X-Sandbox-Auth`` to every request a sandbox makes to the API,
    so the runner never holds the secret. Use it as a router dependency.

    Args:
        settings: API settings holding the expected value.
        x_sandbox_auth: Value of the ``X-Sandbox-Auth`` header, if sent.

    Raises:
        HTTPException: 401 if the header is missing or wrong.
    """
    expected = settings.SANDBOX_AUTH_SECRET.get_secret_value()
    if x_sandbox_auth is None or not hmac.compare_digest(
        x_sandbox_auth.encode(), expected.encode()
    ):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid sandbox auth.")


def get_turn_token(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> str:
    """Return the turn token a runner sends as ``Authorization: Bearer``.

    Only its presence is checked here; core checks it against the turn.

    Args:
        credentials: The parsed ``Authorization`` header, if sent.

    Returns:
        The raw token.

    Raises:
        HTTPException: 401 if no bearer token was sent.
    """
    if credentials is None:
        raise unauthorized("Missing turn token.")
    return credentials.credentials


TurnToken = Annotated[str, Depends(get_turn_token)]

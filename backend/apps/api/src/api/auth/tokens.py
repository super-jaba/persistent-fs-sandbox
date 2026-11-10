import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import jwt


class InvalidTokenError(Exception):
    """Raised when an access token is malformed, badly signed or expired."""


@dataclass(frozen=True, slots=True)
class AccessToken:
    """A signed access token.

    Attributes:
        token: The encoded JWT.
        expires_at: When the token stops being accepted.
    """

    token: str
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class TokenCodec:
    """Issue and verify JWT access tokens that identify a user.

    Attributes:
        secret: Key that signs and verifies tokens.
        ttl: How long an issued token stays valid.
        algorithm: JWT signing algorithm.

    Example::

        codec = TokenCodec(secret="...", ttl=timedelta(hours=1))
        access = codec.issue(user.id)
        assert codec.decode(access.token) == user.id
    """

    secret: str
    ttl: timedelta
    algorithm: str = "HS256"

    def issue(self, user_id: uuid.UUID) -> AccessToken:
        """Issue an access token for a user.

        Args:
            user_id: Id of the user the token identifies.

        Returns:
            The token and its expiry.
        """
        now = datetime.now(UTC)
        expires_at = now + self.ttl
        payload = {"sub": str(user_id), "iat": now, "exp": expires_at}
        token = jwt.encode(payload, self.secret, algorithm=self.algorithm)
        return AccessToken(token=token, expires_at=expires_at)

    def decode(self, token: str) -> uuid.UUID:
        """Verify an access token and return the user it identifies.

        Args:
            token: Encoded JWT, as issued by ``issue``.

        Returns:
            Id of the user the token was issued for.

        Raises:
            InvalidTokenError: If the token is malformed, badly signed, expired or
                its subject isn't a user id.
        """
        try:
            payload = jwt.decode(
                token,
                self.secret,
                algorithms=[self.algorithm],
                options={"require": ["sub", "exp"]},
            )
            return uuid.UUID(payload["sub"])
        except (jwt.PyJWTError, ValueError) as exc:
            raise InvalidTokenError("Invalid access token.") from exc

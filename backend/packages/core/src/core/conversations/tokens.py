import hashlib
import hmac
import secrets


def new_turn_token() -> tuple[str, str]:
    """Mint the bearer token a turn's runner authenticates with.

    Returns:
        The token, to hand to the runner once, and its hash, to store on the turn.
    """
    token = secrets.token_urlsafe(32)
    return token, hash_turn_token(token)


def hash_turn_token(token: str) -> str:
    """Return the form a turn token is stored in.

    Args:
        token: Token from ``new_turn_token``.

    Returns:
        The sha256 hex digest of the token.
    """
    return hashlib.sha256(token.encode()).hexdigest()


def token_matches(token: str, token_hash: str) -> bool:
    """Check a presented turn token against a stored hash in constant time.

    Args:
        token: Token sent by the runner.
        token_hash: ``Turn.token_hash`` of the turn it claims.

    Returns:
        True if ``token`` hashes to ``token_hash``.
    """
    return hmac.compare_digest(hash_turn_token(token), token_hash)

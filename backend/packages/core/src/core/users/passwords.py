from pwdlib import PasswordHash

_hasher = PasswordHash.recommended()


def hash_password(password: str) -> str:
    """Hash a password for storage in ``User.password_hash``.

    Args:
        password: Plain-text password.

    Returns:
        A self-describing hash (algorithm, parameters and salt included).
    """
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    """Check a password against a hash produced by ``hash_password``.

    Args:
        password: Plain-text password to check.
        password_hash: Stored hash to check against.

    Returns:
        True if the password matches the hash.
    """
    return _hasher.verify(password, password_hash)

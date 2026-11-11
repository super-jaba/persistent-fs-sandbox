import logging
import re
import uuid

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from core.infra.database.tables import User

from .errors import InvalidPasswordError, InvalidUsernameError, UsernameTakenError
from .passwords import hash_password

logger = logging.getLogger(__name__)

USERNAME_PATTERN = re.compile(r"[a-z0-9_.-]{3,32}")
PASSWORD_MIN_LENGTH = 8
PASSWORD_MAX_LENGTH = 128


def normalize_username(username: str) -> str:
    """Return the canonical form a username is stored and looked up by.

    Args:
        username: Username as entered by the user.

    Returns:
        The username stripped of surrounding whitespace and lower-cased.
    """
    return username.strip().lower()


async def create_user(session: AsyncSession, username: str, password: str) -> User:
    """Create a user and commit it.

    Args:
        session: Session to write with. It is committed on success.
        username: 3-32 characters of letters, digits, ``_``, ``.`` or ``-``;
            case-insensitive, stored lower-cased.
        password: 8-128 characters.

    Returns:
        The created user.

    Raises:
        InvalidUsernameError: If ``username`` doesn't satisfy the policy.
        InvalidPasswordError: If ``password`` doesn't satisfy the policy.
        UsernameTakenError: If a user with the same username already exists.
    """
    username = normalize_username(username)
    if not USERNAME_PATTERN.fullmatch(username):
        raise InvalidUsernameError(
            "Username must be 3-32 characters of letters, digits, '_', '.' or '-'."
        )
    if not PASSWORD_MIN_LENGTH <= len(password) <= PASSWORD_MAX_LENGTH:
        raise InvalidPasswordError(
            f"Password must be {PASSWORD_MIN_LENGTH}-{PASSWORD_MAX_LENGTH} characters."
        )

    user = User(username=username, password_hash=hash_password(password))
    session.add(user)
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise UsernameTakenError(f"Username {username!r} is already taken.") from exc
    logger.info("Created user %s (username=%s)", user.id, username)
    return user


async def get_user(session: AsyncSession, user_id: uuid.UUID) -> User | None:
    """Fetch a user by id.

    Args:
        session: Session to read with.
        user_id: Id of the user.

    Returns:
        The user, or None if it doesn't exist.
    """
    logger.debug("Getting user %s", user_id)
    return await session.get(User, user_id)


async def get_user_by_username(session: AsyncSession, username: str) -> User | None:
    """Fetch a user by username, matched case-insensitively.

    Args:
        session: Session to read with.
        username: Username as entered by the user.

    Returns:
        The user, or None if it doesn't exist.
    """
    logger.debug("Getting user by username %r", username)
    return await session.scalar(
        select(User).where(User.username == normalize_username(username))
    )

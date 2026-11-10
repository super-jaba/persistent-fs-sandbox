from sqlalchemy import String
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base
from .mixins import IdMixin, TimestampedMixin


class User(IdMixin, TimestampedMixin, Base):
    """An account that can sign in.

    Attributes:
        username: Unique login name, stored lower-cased.
        password_hash: Hash produced by ``core.users.passwords.hash_password``.
    """

    __tablename__ = "users"

    username: Mapped[str] = mapped_column(String(32), unique=True)
    password_hash: Mapped[str]

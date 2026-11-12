"""Database access: session management and ORM table primitives."""

from .entra import POSTGRES_SCOPE, use_entra_auth
from .session import DatabaseSessionManager
from .tables import Base, IdMixin, TimestampedMixin

__all__ = [
    "POSTGRES_SCOPE",
    "Base",
    "DatabaseSessionManager",
    "IdMixin",
    "TimestampedMixin",
    "use_entra_auth",
]

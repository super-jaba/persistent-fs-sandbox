import uuid
from datetime import datetime

from sqlalchemy import DateTime, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column


class IdMixin:
    """Add a UUID primary key, generated client-side as a time-ordered UUIDv7."""

    # Negative sort_order puts the key first in DDL, ahead of subclass columns.
    id: Mapped[uuid.UUID] = mapped_column(
        Uuid, primary_key=True, default=uuid.uuid7, sort_order=-10
    )


class TimestampedMixin:
    """Add timezone-aware ``created_at`` and ``updated_at`` columns set by the database.

    ``updated_at`` is refreshed on every ORM update; bulk or raw SQL updates bypass it.
    """

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), sort_order=10
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        sort_order=10,
    )

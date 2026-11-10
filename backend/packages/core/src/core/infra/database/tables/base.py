from sqlalchemy import MetaData
from sqlalchemy.ext.asyncio import AsyncAttrs
from sqlalchemy.orm import DeclarativeBase

# Deterministic constraint names, so Alembic can reliably alter and drop them.
NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(AsyncAttrs, DeclarativeBase):
    """Declarative base for every table in the application.

    ``AsyncAttrs`` exposes ``obj.awaitable_attrs.<name>`` to load lazy attributes
    without implicit IO under asyncio.

    Example::

        class Document(IdMixin, TimestampedMixin, Base):
            __tablename__ = "document"

            title: Mapped[str]
    """

    metadata = MetaData(naming_convention=NAMING_CONVENTION)

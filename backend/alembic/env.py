import asyncio
from logging.config import fileConfig

from alembic import context
from azure.identity.aio import DefaultAzureCredential
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config

from core._settings import get_core_settings
from core.infra.database import use_entra_auth
from core.infra.database.tables import Base

# this is the Alembic Config object, which provides
# access to the values within the .ini file in use.
config = context.config

# The URL comes from DATABASE_URL (env var or packages/core/.env), not alembic.ini.
# "%" is escaped because Alembic's config interpolates it.
config.set_main_option(
    "sqlalchemy.url", get_core_settings().DATABASE_URL.replace("%", "%%")
)

# Interpret the config file for Python logging.
# This line sets up loggers basically.
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# Importing the tables package registers every table on Base.metadata,
# which autogenerate compares against the database.
target_metadata = Base.metadata

# other values from the config, defined by the needs of env.py,
# can be acquired:
# my_important_option = config.get_main_option("my_important_option")
# ... etc.


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode.

    This configures the context with just a URL
    and not an Engine, though an Engine is acceptable
    here as well.  By skipping the Engine creation
    we don't even need a DBAPI to be available.

    Calls to context.execute() here emit the given string to the
    script output.

    """
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )

    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=target_metadata)

    with context.begin_transaction():
        # The server-wide statement_timeout guards the app; a migration may
        # legitimately take longer (an index, a backfill). Set for the session, so
        # it also holds in autocommit blocks (CREATE INDEX CONCURRENTLY); the
        # connection is direct, never via PgBouncer, and NullPool discards it after.
        connection.exec_driver_sql("SET statement_timeout = 0")
        context.run_migrations()


async def run_async_migrations() -> None:
    """In this scenario we need to create an Engine
    and associate a connection with the context.

    """

    connectable = async_engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    credential = None
    if get_core_settings().DATABASE_ENTRA_AUTH:
        credential = DefaultAzureCredential()
        use_entra_auth(connectable, credential)

    try:
        async with connectable.connect() as connection:
            await connection.run_sync(do_run_migrations)
    finally:
        await connectable.dispose()
        if credential is not None:
            await credential.close()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode."""

    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()

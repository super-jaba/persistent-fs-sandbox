from typing import Any

from azure.core.credentials_async import AsyncTokenCredential
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncEngine

# Token audience of Azure Database for PostgreSQL.
POSTGRES_SCOPE = "https://ossrdbms-aad.database.windows.net/.default"


def use_entra_auth(engine: AsyncEngine, credential: AsyncTokenCredential) -> None:
    """Sign every new connection of an engine in with a Microsoft Entra token.

    The user name stays the one in the engine's URL: the Entra principal's name on
    the server (for a managed identity, the identity's name). The password is
    replaced by a token for ``POSTGRES_SCOPE``, fetched when each connection opens
    (asyncpg awaits a callable password), so pooled connections never need a
    refresh. Only asyncpg engines are supported.

    Args:
        engine: Engine whose connections to authenticate.
        credential: Source of tokens. The caller keeps it open while the engine is
            in use and closes it afterwards.

    Example::

        async with DefaultAzureCredential() as credential:
            engine = create_async_engine(
                "postgresql+asyncpg://id-agents-api-h@psql-x.postgres.database.azure.com/app?ssl=require"
            )
            use_entra_auth(engine, credential)
    """

    async def token() -> str:
        return (await credential.get_token(POSTGRES_SCOPE)).token

    @event.listens_for(engine.sync_engine, "do_connect")
    def _set_password(
        dialect: Any, conn_rec: Any, cargs: Any, cparams: dict[str, Any]
    ) -> None:
        cparams["password"] = token

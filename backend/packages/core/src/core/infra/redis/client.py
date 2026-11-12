from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Any

from redis.asyncio import Redis
from redis.asyncio.retry import Retry
from redis.backoff import ExponentialWithJitterBackoff
from redis.exceptions import ConnectionError, TimeoutError
from redis_entraid.cred_provider import create_from_default_azure_credential

# Token audience of Azure Managed Redis.
REDIS_SCOPE = "https://redis.azure.com/.default"
# Read timeout of every command. It must exceed the longest XREAD BLOCK
# (``read_events``' ``block_ms``), or an idle stream times out instead of
# returning nothing; redis-py's default is 5 s.
SOCKET_TIMEOUT_S = 60.0


@asynccontextmanager
async def open_redis(
    url: str, *, entra_auth: bool = False, max_connections: int = 500
) -> AsyncGenerator[Redis]:
    """Open a Redis client and close it when the block exits.

    Responses are decoded as UTF-8 strings. Commands that fail on a dropped
    connection are retried on a new one, a few times with backoff.

    With ``entra_auth`` every new connection signs in with an Entra token from a
    ``DefaultAzureCredential`` (in Azure, ``AZURE_CLIENT_ID`` picks the managed
    identity; locally it is ``az login``). Azure Managed Redis closes a
    connection when its token expires; the retry then reconnects with a fresh one.

    Args:
        url: ``redis://host:port`` locally, ``rediss://host:10000`` in Azure. No
            password in it when ``entra_auth`` is set.
        entra_auth: Sign in with Entra ID instead of the URL's credentials.
        max_connections: Pool size. Every open SSE stream holds a connection in a
            blocking read, so size it above the streams one process serves.

    Returns:
        The ``async with`` block receives the client.

    Example::

        async with open_redis(settings.REDIS_URL, entra_auth=True) as redis:
            app.state.redis = redis
            yield
    """
    kwargs: dict[str, Any] = {}
    if entra_auth:
        kwargs["credential_provider"] = create_from_default_azure_credential(
            (REDIS_SCOPE,)
        )
    client = Redis.from_url(
        url,
        decode_responses=True,
        max_connections=max_connections,
        retry=Retry(ExponentialWithJitterBackoff(base=0.1, cap=2), 3),
        retry_on_error=[ConnectionError, TimeoutError],
        health_check_interval=30,
        socket_keepalive=True,
        socket_timeout=SOCKET_TIMEOUT_S,
        **kwargs,
    )
    try:
        yield client
    finally:
        await client.aclose()

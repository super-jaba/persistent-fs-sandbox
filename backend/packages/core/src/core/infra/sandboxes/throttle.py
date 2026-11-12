import asyncio
import logging
import random
import time
from collections.abc import Awaitable, Callable

from azure.core.exceptions import HttpResponseError

logger = logging.getLogger(__name__)

# The Sandboxes API allows 3,000 requests a minute per region and subscription,
# shared by every caller. The API runs up to 3 replicas, each with its own limiter.
DEFAULT_REQUESTS_PER_MINUTE = 900
_RETRIES = 5
_FIRST_DELAY_S = 1.0
_MAX_DELAY_S = 20.0


class SandboxThrottle:
    """Paces calls to the Sandboxes API and retries the ones it rejects with 429.

    A token bucket per process: at most ``requests_per_minute`` calls, with bursts
    of up to a tenth of that. The SDK doesn't retry 429s itself.

    Example::

        throttle = SandboxThrottle()
        sandbox = await throttle.call(lambda: client.get_sandbox(sandbox_id))
    """

    def __init__(self, requests_per_minute: int = DEFAULT_REQUESTS_PER_MINUTE) -> None:
        """Create a throttle with a full bucket.

        Args:
            requests_per_minute: Most calls this process makes per minute.
        """
        self._rate = requests_per_minute / 60
        self._capacity = max(1.0, requests_per_minute / 10)
        self._tokens = self._capacity
        self._updated = time.monotonic()
        self._lock = asyncio.Lock()

    async def call[T](self, request: Callable[[], Awaitable[T]]) -> T:
        """Run one Sandboxes API call when the rate allows, retrying 429s.

        Args:
            request: Makes the call; invoked again for each retry.

        Returns:
            What ``request`` returns.

        Raises:
            HttpResponseError: The call failed with something other than 429, or
                still got 429 after the retries.
        """
        delay = _FIRST_DELAY_S
        for attempt in range(_RETRIES + 1):
            await self._take()
            try:
                return await request()
            except HttpResponseError as exc:
                if exc.status_code != 429 or attempt == _RETRIES:
                    raise
                wait = _retry_after(exc) or delay * random.uniform(0.5, 1.0)
                logger.warning("Sandboxes API throttled us; retrying in %.1fs", wait)
                await asyncio.sleep(wait)
                delay = min(delay * 2, _MAX_DELAY_S)
        raise AssertionError("unreachable")

    async def _take(self) -> None:
        async with self._lock:
            while True:
                now = time.monotonic()
                self._tokens = min(
                    self._capacity, self._tokens + (now - self._updated) * self._rate
                )
                self._updated = now
                if self._tokens >= 1:
                    self._tokens -= 1
                    return
                await asyncio.sleep((1 - self._tokens) / self._rate)


def _retry_after(exc: HttpResponseError) -> float | None:
    headers = getattr(exc.response, "headers", None) or {}
    value = headers.get("Retry-After")
    try:
        return min(float(value), _MAX_DELAY_S) if value else None
    except ValueError:
        return None

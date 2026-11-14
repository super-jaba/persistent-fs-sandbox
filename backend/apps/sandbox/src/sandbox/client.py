"""HTTP client for the API's ``/internal`` routes (the runner's only way out)."""

import asyncio
import json
import logging
import random
import ssl
import time
import uuid
from collections.abc import Awaitable, Callable
from types import TracebackType
from typing import Any, Self

import httpx
import truststore

from agent_protocol import (
    SESSION_ENTRIES,
    TURN_COMPLETE,
    TURN_ENTRIES,
    TURN_EVENTS,
    TURN_HEARTBEAT,
    TURN_START,
    EntryAck,
    EntryBatch,
    EventBatch,
    TurnResult,
)

from .errors import ApiUnavailable, Rejected, RunnerError, Superseded

logger = logging.getLogger(__name__)

# Backoff between attempts: doubles from the first delay up to the cap, with jitter.
_FIRST_DELAY_S = 0.5
_MAX_DELAY_S = 8.0
_CONNECT_TIMEOUT_S = 10.0
# Live events are a preview: a slow POST is dropped rather than waited for.
_EVENTS_TIMEOUT_S = 5.0
# A heartbeat is sent every few seconds; a slow one is dropped, the next follows.
_HEARTBEAT_TIMEOUT_S = 5.0


class _RetryableStatus(Exception):
    """A 5xx or 429 answer; retried like a network error."""


class ApiClient:
    """Calls the ``/internal`` routes for one turn, with the turn's bearer token.

    The egress proxy adds ``X-Sandbox-Auth``; the client sends it only when given
    ``sandbox_auth`` (runs outside a sandbox). Responses
    follow ``agent_protocol.routes``: 2xx succeeds; 409 raises ``Superseded``; any
    other 4xx raises ``Rejected``; 5xx, 429, timeouts and network errors are retried
    with backoff for ``retry_s``, then raise ``ApiUnavailable``.

    TLS is verified against the system trust store (``truststore``) rather than
    certifi, so the egress proxy's certificate is accepted.

    Example::

        async with ApiClient(
            base_url=str(spec.api_base_url),
            turn_id=spec.turn_id,
            token=spec.token.get_secret_value(),
            retry_s=settings.SAVE_RETRY_S,
            request_timeout_s=settings.REQUEST_TIMEOUT_S,
        ) as api:
            await api.start()
            entries = await api.load_entries(spec.session_id)
            await api.post_entries(EntryBatch(session_id=sid, entries=new))
            await api.complete(TurnResult(status=TurnOutcome.COMPLETED))
    """

    def __init__(
        self,
        *,
        base_url: str,
        turn_id: uuid.UUID,
        token: str,
        retry_s: float,
        request_timeout_s: float,
        sandbox_auth: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        """Create the client; use it as an async context manager to close it.

        Args:
            base_url: Base URL of the API, from ``TurnSpec.api_base_url``.
            turn_id: The turn every call is made for.
            token: The turn's bearer token, in plain text.
            retry_s: How long to keep retrying a failing call, in seconds.
            request_timeout_s: Read/write timeout of each single request.
            sandbox_auth: ``X-Sandbox-Auth`` value to send yourself; None in a
                sandbox, where the egress proxy adds it.
            transport: httpx transport to use instead of the network (tests).
        """
        self._turn_id = turn_id
        self._retry_s = retry_s
        headers = {"Authorization": f"Bearer {token}"}
        if sandbox_auth is not None:
            headers["X-Sandbox-Auth"] = sandbox_auth
        self._http = httpx.AsyncClient(
            base_url=base_url,
            headers=headers,
            timeout=httpx.Timeout(request_timeout_s, connect=_CONNECT_TIMEOUT_S),
            verify=truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT),
            transport=transport,
        )

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self._http.aclose()

    async def start(self) -> None:
        """Check in with the API; call it before the agent does anything.

        Only a successful check-in lets the agent start: the API answers 409 if
        the turn was stopped first. Retried like a save; repeating a check-in that
        succeeded is harmless.

        Raises:
            Superseded: The turn was stopped before it started.
            Rejected: The API refused the request (4xx other than 409).
            ApiUnavailable: The API kept failing for the whole retry window.
        """
        path = TURN_START.format(turn_id=self._turn_id)

        async def attempt() -> None:
            _raise_for_status(await self._http.post(path))

        await self._retrying("check in", attempt)

    async def load_entries(self, session_id: uuid.UUID | str) -> list[dict[str, Any]]:
        """Fetch every saved transcript entry of a session, in ``seq`` order.

        Args:
            session_id: Claude session to load.

        Returns:
            The entries as the CLI wrote them; empty if none are saved.

        Raises:
            Superseded: The turn is no longer running.
            Rejected: The API refused the request (4xx other than 409).
            ApiUnavailable: The API kept failing for the whole retry window.
            RunnerError: A line of the response isn't a JSON object.
        """
        path = SESSION_ENTRIES.format(session_id=session_id)

        async def attempt() -> list[dict[str, Any]]:
            entries: list[dict[str, Any]] = []
            async with self._http.stream("GET", path) as response:
                if not response.is_success:
                    await response.aread()
                _raise_for_status(response)
                async for line in response.aiter_lines():
                    if line.strip():
                        entries.append(_parse_entry(line))
            return entries

        return await self._retrying("load entries", attempt)

    async def post_entries(self, batch: EntryBatch) -> EntryAck:
        """Save transcript entries; returns once the API has committed them.

        Args:
            batch: The entries to save, in file order.

        Returns:
            The API's acknowledgement.

        Raises:
            Superseded: The turn is no longer running.
            Rejected: The API refused the request (4xx other than 409).
            ApiUnavailable: The API kept failing for the whole retry window.
        """
        path = TURN_ENTRIES.format(turn_id=self._turn_id)
        body = batch.model_dump_json()

        async def attempt() -> EntryAck:
            response = await self._http.post(
                path, content=body, headers={"Content-Type": "application/json"}
            )
            _raise_for_status(response)
            return EntryAck.model_validate_json(response.content)

        return await self._retrying("save entries", attempt)

    async def post_events(self, batch: EventBatch) -> None:
        """Send a batch of live events once, without retrying.

        The caller keeps the batch and tries again later; the API drops events it
        already has, so a resend is harmless.

        Args:
            batch: Events in ``seq`` order.

        Raises:
            Superseded: The turn is no longer running.
            Rejected: The API refused the request (4xx other than 409).
            httpx.HTTPError: Network error or timeout.
            RunnerError: The API answered 5xx or 429.
        """
        response = await self._http.post(
            TURN_EVENTS.format(turn_id=self._turn_id),
            content=batch.model_dump_json(),
            headers={"Content-Type": "application/json"},
            timeout=_EVENTS_TIMEOUT_S,
        )
        try:
            _raise_for_status(response)
        except _RetryableStatus as exc:
            raise RunnerError(str(exc)) from exc

    async def heartbeat(self) -> None:
        """Tell the API this runner is alive; one attempt, never retried.

        Any failure other than a 409 is logged and ignored: the next heartbeat
        follows a few seconds later.

        Raises:
            Superseded: The turn is no longer running.
        """
        try:
            response = await self._http.post(
                TURN_HEARTBEAT.format(turn_id=self._turn_id),
                timeout=_HEARTBEAT_TIMEOUT_S,
            )
            _raise_for_status(response)
        except Superseded:
            raise
        except Exception as exc:
            logger.debug("Heartbeat failed: %r", exc)

    async def complete(self, result: TurnResult) -> None:
        """Report how the turn ended.

        A 409 after an attempt that may have reached the API (a timeout or 5xx
        once the request was sent) counts as success: the earlier attempt most
        likely finished the turn and only its response was lost.

        Args:
            result: The turn's outcome.

        Raises:
            Superseded: The turn was already finished by someone else.
            Rejected: The API refused the request (4xx other than 409).
            ApiUnavailable: The API kept failing for the whole retry window.
        """
        path = TURN_COMPLETE.format(turn_id=self._turn_id)
        body = result.model_dump_json()
        maybe_delivered = False

        async def attempt() -> None:
            nonlocal maybe_delivered
            try:
                response = await self._http.post(
                    path, content=body, headers={"Content-Type": "application/json"}
                )
            except httpx.ConnectError, httpx.ConnectTimeout:
                raise
            except httpx.TransportError:
                maybe_delivered = True
                raise
            if response.status_code == 409 and maybe_delivered:
                logger.info("Turn already completed by an earlier attempt")
                return
            if response.status_code >= 500:
                maybe_delivered = True
            _raise_for_status(response)

        await self._retrying("complete turn", attempt)

    async def _retrying[T](self, what: str, attempt: Callable[[], Awaitable[T]]) -> T:
        deadline = time.monotonic() + self._retry_s
        delay = _FIRST_DELAY_S
        attempts = 0
        while True:
            attempts += 1
            try:
                return await attempt()
            except (httpx.TransportError, _RetryableStatus) as exc:
                wait = delay * random.uniform(0.5, 1.0)
                if time.monotonic() + wait >= deadline:
                    raise ApiUnavailable(
                        f"Couldn't {what} after {attempts} attempts: {exc!r}"
                    ) from exc
                logger.warning(
                    "Couldn't %s (attempt %d), retrying in %.1fs: %r",
                    what,
                    attempts,
                    wait,
                    exc,
                )
                await asyncio.sleep(wait)
                delay = min(delay * 2, _MAX_DELAY_S)


def _raise_for_status(response: httpx.Response) -> None:
    status = response.status_code
    if response.is_success:
        return
    if status == 409:
        raise Superseded(f"{response.request.url.path}: turn is no longer running")
    if status == 429 or status >= 500:
        raise _RetryableStatus(f"HTTP {status}")
    raise Rejected(
        f"{response.request.url.path}: HTTP {status}: {response.text[:500]}",
        status_code=status,
    )


def _parse_entry(line: str) -> dict[str, Any]:
    entry = json.loads(line)
    if not isinstance(entry, dict):
        raise RunnerError("Saved entry is not a JSON object")
    return entry

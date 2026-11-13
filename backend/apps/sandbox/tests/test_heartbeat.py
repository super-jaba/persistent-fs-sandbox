import asyncio
import uuid

import httpx
import pytest

from agent_protocol import TURN_HEARTBEAT

from sandbox.client import ApiClient
from sandbox.errors import Superseded
from sandbox.state import TurnState
from sandbox.turn import _heartbeat_loop

TURN_ID = uuid.uuid4()


def _client(*answers: int | Exception) -> tuple[ApiClient, list[httpx.Request]]:
    """A client whose heartbeats get these answers in turn, then 204s."""
    queue = list(answers)
    requests: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        answer = queue.pop(0) if queue else 204
        if isinstance(answer, Exception):
            raise answer
        return httpx.Response(answer)

    client = ApiClient(
        base_url="https://api.example.com",
        turn_id=TURN_ID,
        token="t0ken",
        retry_s=1,
        request_timeout_s=1,
        transport=httpx.MockTransport(handle),
    )
    return client, requests


@pytest.mark.parametrize("answer", [204, 500, 429, httpx.ConnectError("down")], ids=str)
def test_heartbeat_ignores_everything_but_409(answer):
    async def body():
        client, requests = _client(answer)
        async with client:
            await client.heartbeat()
        (request,) = requests
        assert request.method == "POST"
        assert request.url.path == TURN_HEARTBEAT.format(turn_id=TURN_ID)
        assert request.headers["Authorization"] == "Bearer t0ken"

    asyncio.run(body())


def test_heartbeat_409_means_superseded():
    async def body():
        client, _ = _client(409)
        async with client:
            with pytest.raises(Superseded):
                await client.heartbeat()

    asyncio.run(body())


def test_heartbeat_loop_stops_the_turn_on_409():
    async def body():
        client, requests = _client(204, 503, 409)
        state = TurnState()
        async with client:
            await asyncio.wait_for(_heartbeat_loop(client, state, 0.01), timeout=5)
        assert len(requests) == 3
        assert state.superseded
        assert state.stopped.is_set()

    asyncio.run(body())

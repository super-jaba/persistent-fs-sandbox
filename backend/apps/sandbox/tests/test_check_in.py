import asyncio
import functools
import uuid

import httpx
import pytest

from agent_protocol import TURN_START, TurnSpec

from sandbox import turn
from sandbox.client import ApiClient
from sandbox.errors import Superseded
from sandbox.settings import Settings
from sandbox.turn import ExitCode, run_turn

TURN_ID = uuid.uuid4()


def _transport(*answers: int) -> tuple[httpx.MockTransport, list[str]]:
    """A transport answering with these statuses in turn, then 204s."""
    queue = list(answers)
    paths: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path)
        return httpx.Response(queue.pop(0) if queue else 204)

    return httpx.MockTransport(handle), paths


def _client(transport: httpx.MockTransport) -> ApiClient:
    return ApiClient(
        base_url="https://api.example.com",
        turn_id=TURN_ID,
        token="t0ken",
        retry_s=5,
        request_timeout_s=1,
        transport=transport,
    )


def test_check_in_retries_until_the_api_answers():
    async def body():
        transport, paths = _transport(503, 204)
        async with _client(transport) as client:
            await client.start()
        assert paths == [TURN_START.format(turn_id=TURN_ID)] * 2

    asyncio.run(body())


def test_check_in_409_means_the_turn_was_stopped():
    async def body():
        transport, paths = _transport(409)
        async with _client(transport) as client:
            with pytest.raises(Superseded):
                await client.start()
        assert len(paths) == 1

    asyncio.run(body())


@pytest.mark.parametrize(
    ("answer", "exit_code"),
    [(409, ExitCode.SUPERSEDED), (503, ExitCode.UNREPORTED)],
    ids=["stopped", "api-down"],
)
def test_a_runner_turned_away_never_starts_the_agent(monkeypatch, answer, exit_code):
    transport, paths = _transport(*[answer] * 100)
    monkeypatch.setattr(
        turn, "ApiClient", functools.partial(ApiClient, transport=transport)
    )

    def no_agent(*args, **kwargs):
        raise AssertionError("the agent was started")

    monkeypatch.setattr(turn, "ClaudeSDKClient", no_agent)
    spec = TurnSpec(
        turn_id=TURN_ID,
        conversation_id=uuid.uuid4(),
        prompt="Hello",
        session_id=None,
        api_base_url="https://api.example.com",  # pyright: ignore[reportArgumentType]
        token="t0ken",  # pyright: ignore[reportArgumentType]
        max_turns=10,
        timeout_s=60,
    )

    code = asyncio.run(run_turn(spec, Settings(SAVE_RETRY_S=0.5)))

    assert code is exit_code
    # Nothing but check-ins: no heartbeat, no history load, no report.
    assert set(paths) == {TURN_START.format(turn_id=TURN_ID)}

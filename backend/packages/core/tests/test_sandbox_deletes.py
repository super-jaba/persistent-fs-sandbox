"""Deleting sandboxes while someone else is deleting them too.

The API's launch and the recovery loop can both delete one sandbox at once, and
Azure answers the second DELETE with 409. These run against a fake SDK client, so
they need neither Azure nor the local services.
"""

import asyncio
from dataclasses import dataclass, field
from types import SimpleNamespace

import pytest
from azure.core.exceptions import HttpResponseError, ResourceNotFoundError

from core.infra.sandboxes import azure
from core.infra.sandboxes.azure import AzureSandboxes
from core.infra.sandboxes.models import SandboxSpec


def _http_error(status_code: int) -> HttpResponseError:
    error = HttpResponseError(message=f"HTTP {status_code}")
    error.status_code = status_code
    return error


@dataclass
class FakeSandbox:
    """One sandbox as the fake data plane sees it.

    Attributes:
        state: Its state, or None once it is gone.
        delete_errors: Status codes the next DELETEs fail with, in order; a
            DELETE with none left is accepted.
        gets_while_deleting: How many GETs still find it Deleting after an
            accepted DELETE.
        deletes: How many DELETEs were sent.
        gets: How many GETs were sent.
    """

    state: str | None
    delete_errors: list[int] = field(default_factory=list)
    gets_while_deleting: int = 1
    deletes: int = 0
    gets: int = 0

    async def delete(self) -> None:
        self.deletes += 1
        if self.state is None:
            raise ResourceNotFoundError("Sandbox not found")
        if self.delete_errors:
            raise _http_error(self.delete_errors.pop(0))
        self.state = "Deleting"

    async def get(self) -> SimpleNamespace:
        self.gets += 1
        if self.state is None:
            raise ResourceNotFoundError("Sandbox not found")
        if self.state == "Deleting":
            if self.gets_while_deleting <= 0:
                self.state = None
                raise ResourceNotFoundError("Sandbox not found")
            self.gets_while_deleting -= 1
        return SimpleNamespace(state=self.state)


class FakeGroupClient:
    def __init__(self, sandbox: FakeSandbox) -> None:
        self.sandbox = sandbox

    def get_sandbox_client(self, sandbox_id: str) -> FakeSandbox:
        return self.sandbox


def _sandboxes(sandbox: FakeSandbox) -> AzureSandboxes:
    return AzureSandboxes(
        FakeGroupClient(sandbox),  # pyright: ignore[reportArgumentType]
        spec=SandboxSpec(),
        volume_identity_id="identity",
    )


@pytest.fixture(autouse=True)
def fast_polls(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(azure, "DELETE_POLL_SECONDS", 0)


def test_delete_waits_for_a_delete_already_in_progress():
    sandbox = FakeSandbox(state="Deleting", delete_errors=[409], gets_while_deleting=2)

    asyncio.run(_sandboxes(sandbox).delete_sandbox("sbx"))

    assert sandbox.state is None
    assert sandbox.deletes == 1


def test_delete_asks_again_when_azure_refused_it_while_busy():
    sandbox = FakeSandbox(state="Running", delete_errors=[409])

    asyncio.run(_sandboxes(sandbox).delete_sandbox("sbx"))

    assert sandbox.state is None
    assert sandbox.deletes == 2


def test_delete_of_a_missing_sandbox_returns_at_once():
    sandbox = FakeSandbox(state=None)

    asyncio.run(_sandboxes(sandbox).delete_sandbox("sbx"))

    assert (sandbox.deletes, sandbox.gets) == (1, 0)


def test_delete_times_out_if_the_sandbox_stays(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(azure, "DELETE_TIMEOUT_SECONDS", 0.05)
    monkeypatch.setattr(azure, "DELETE_POLL_SECONDS", 0.01)
    sandbox = FakeSandbox(state="Running", gets_while_deleting=10**6)

    with pytest.raises(TimeoutError):
        asyncio.run(_sandboxes(sandbox).delete_sandbox("sbx"))


def test_begin_delete_accepts_a_conflict_but_not_other_errors():
    busy = FakeSandbox(state="Deleting", delete_errors=[409])
    broken = FakeSandbox(state="Running", delete_errors=[500])

    asyncio.run(_sandboxes(busy).begin_delete_sandbox("sbx"))
    with pytest.raises(HttpResponseError):
        asyncio.run(_sandboxes(broken).begin_delete_sandbox("sbx"))

    assert busy.deletes == 1

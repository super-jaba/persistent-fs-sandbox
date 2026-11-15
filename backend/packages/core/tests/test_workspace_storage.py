import asyncio
from typing import cast

import pytest
from sqlalchemy import update

from core.infra.azure import AzureInfra
from core.infra.database.tables import Conversation, Workspace, WorkspaceStatus
from core.infra.errors import VolumeInUseError
from core.workspaces import WorkspaceNotFoundError, ensure_workspace_storage


class _Storage:
    """Stands in for the blob and sandbox clients ``ensure_workspace_storage`` uses.

    Attributes:
        calls: Every call made, in order, as ``(method, name)``.
        held: Connections checked out of the pool during each ensure call.
        on_volume: Awaited inside ``ensure_volume``, to change things meanwhile.
        volume_in_use: ``delete_volume`` raises ``VolumeInUseError``.
    """

    def __init__(self, world) -> None:
        self._pool = world.db.engine.pool
        self.calls: list[tuple[str, str]] = []
        self.held: list[int] = []
        self.on_volume = None
        self.volume_in_use = False

    # WorkspaceBlobStore
    async def ensure_container(self, name: str) -> None:
        self.held.append(self._pool.checkedout())
        self.calls.append(("ensure_container", name))

    def container_resource_id(self, name: str) -> str:
        return f"/containers/{name}"

    async def delete_container(self, name: str) -> None:
        self.calls.append(("delete_container", name))

    # AzureSandboxes
    async def ensure_volume(self, name: str, *, container_resource_id: str) -> None:
        self.held.append(self._pool.checkedout())
        self.calls.append(("ensure_volume", name))
        if self.on_volume is not None:
            await self.on_volume()

    async def delete_volume(self, name: str) -> None:
        self.calls.append(("delete_volume", name))
        if self.volume_in_use:
            raise VolumeInUseError(f"Volume {name!r} is used by a sandbox")


class _Infra:
    def __init__(self, storage: _Storage) -> None:
        self.blobs = storage
        self.sandboxes = storage


async def _workspace(world) -> Workspace:
    turn = await world.make_turn(check_in_s=None)
    async with world.db.session() as session:
        conversation = await session.get(Conversation, turn.conversation_id)
        workspace = await session.get(Workspace, conversation.workspace_id)
        session.expunge(workspace)
    return workspace


async def _ensure(world, storage: _Storage, workspace: Workspace) -> Workspace:
    async with world.db.session() as session:
        return await ensure_workspace_storage(
            session, cast(AzureInfra, _Infra(storage)), workspace_id=workspace.id
        )


def test_storage_is_ensured_with_no_connection_held(run):
    async def body(world):
        workspace = await _workspace(world)
        storage = _Storage(world)

        ensured = await _ensure(world, storage, workspace)

        name = workspace.storage_name
        assert ensured.id == workspace.id
        assert storage.calls == [("ensure_container", name), ("ensure_volume", name)]
        assert storage.held == [0, 0]

    run(body)


async def _mark_deleting(world, workspace: Workspace) -> None:
    async with world.db.session() as session:
        await session.execute(
            update(Workspace)
            .where(Workspace.id == workspace.id)
            .values(status=WorkspaceStatus.DELETING)
        )
        await session.commit()


def test_a_workspace_being_deleted_is_refused_before_any_azure_call(run):
    async def body(world):
        workspace = await _workspace(world)
        await _mark_deleting(world, workspace)
        storage = _Storage(world)

        with pytest.raises(WorkspaceNotFoundError):
            await _ensure(world, storage, workspace)

        assert storage.calls == []

    run(body)


def test_a_workspace_deleted_meanwhile_loses_its_storage_again(run):
    async def body(world):
        workspace = await _workspace(world)
        storage = _Storage(world)
        storage.on_volume = lambda: _mark_deleting(world, workspace)

        with pytest.raises(WorkspaceNotFoundError):
            await _ensure(world, storage, workspace)

        name = workspace.storage_name
        assert storage.calls[2:] == [
            ("delete_volume", name),
            ("delete_container", name),
        ]

    run(body)


def test_a_volume_still_mounted_is_left_to_the_delete(run):
    async def body(world):
        workspace = await _workspace(world)
        storage = _Storage(world)
        storage.on_volume = lambda: _mark_deleting(world, workspace)
        storage.volume_in_use = True

        with pytest.raises(WorkspaceNotFoundError):
            await _ensure(world, storage, workspace)

        # Its sandboxes still exist, so the delete hasn't reached the volume yet
        # and will remove the container after it.
        assert storage.calls[2:] == [("delete_volume", workspace.storage_name)]

    run(body)


def test_a_failed_call_still_cleans_up_after_a_delete(run):
    async def body(world):
        workspace = await _workspace(world)
        storage = _Storage(world)

        async def delete_then_fail():
            await _mark_deleting(world, workspace)
            raise RuntimeError("Azure is unreachable")

        storage.on_volume = delete_then_fail

        with pytest.raises(RuntimeError, match="unreachable"):
            await _ensure(world, storage, workspace)

        name = workspace.storage_name
        assert storage.calls[2:] == [
            ("delete_volume", name),
            ("delete_container", name),
        ]

    run(body)


def test_a_failed_call_on_an_active_workspace_deletes_nothing(run):
    async def body(world):
        workspace = await _workspace(world)
        storage = _Storage(world)

        async def fail():
            raise RuntimeError("Azure is unreachable")

        storage.on_volume = fail

        with pytest.raises(RuntimeError, match="unreachable"):
            await _ensure(world, storage, workspace)

        # The next ensure finishes the storage.
        assert [call for call, _ in storage.calls] == [
            "ensure_container",
            "ensure_volume",
        ]

    run(body)


def test_a_cancelled_ensure_still_cleans_up_after_a_delete(run):
    async def body(world):
        workspace = await _workspace(world)
        storage = _Storage(world)
        waiting = asyncio.Event()

        async def delete_then_hang():
            await _mark_deleting(world, workspace)
            waiting.set()
            await asyncio.Event().wait()

        storage.on_volume = delete_then_hang
        ensure = asyncio.create_task(_ensure(world, storage, workspace))
        await waiting.wait()
        ensure.cancel()

        with pytest.raises(asyncio.CancelledError):
            await ensure

        name = workspace.storage_name
        assert storage.calls[2:] == [
            ("delete_volume", name),
            ("delete_container", name),
        ]

    run(body)

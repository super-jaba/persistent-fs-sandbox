import asyncio
import logging
import uuid
from datetime import timedelta

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from core.infra.azure import AzureInfra
from core.infra.database.tables import Conversation, Workspace, WorkspaceStatus
from core.infra.errors import VolumeInUseError
from core.infra.storage import BlobEntry, SignedUrl, WorkspaceBlobStore

from .errors import WorkspaceFileNotFoundError, WorkspaceNotFoundError
from .models import WorkspaceSummary
from .paths import normalize_dir_path, normalize_file_path

logger = logging.getLogger(__name__)

UPLOAD_URL_TTL = timedelta(minutes=15)
DOWNLOAD_URL_TTL = timedelta(minutes=5)
# How long a failed or cancelled ensure waits for its clean-up before leaving it
# to finish in the background.
CLEANUP_WAIT_S = 20

# Clean-ups that outlived the call that started them; kept so they aren't
# garbage collected half-way.
_cleanups: set[asyncio.Task[None]] = set()


async def create_workspace(
    session: AsyncSession, infra: AzureInfra, *, owner_id: uuid.UUID
) -> Workspace:
    """Create a workspace with its blob container and sandbox volume.

    No sandbox is created: each turn gets its own. The row is committed before the
    storage is created, so if that fails the next ``ensure_workspace_storage`` call
    can finish it.

    Args:
        session: Session to write with. It is committed.
        infra: Azure clients to create the storage with.
        owner_id: Id of the user who will own the workspace.

    Returns:
        The workspace.
    """
    workspace = Workspace(owner_id=owner_id)
    session.add(workspace)
    await session.commit()
    logger.info("Created workspace %s for user %s", workspace.id, owner_id)
    return await ensure_workspace_storage(session, infra, workspace_id=workspace.id)


async def ensure_workspace_storage(
    session: AsyncSession, infra: AzureInfra, *, workspace_id: uuid.UUID
) -> Workspace:
    """Make sure a workspace has its blob container and sandbox volume.

    Idempotent: safe to call any number of times, concurrently, and after a crash.
    No lock or transaction is held during the Azure calls, which can take seconds:
    the status is read again after them instead, also when they fail or are
    cancelled. If ``delete_workspace`` started meanwhile, it may have removed the
    storage before these calls recreated it, so this call deletes it again and
    fails.

    Args:
        session: Session to read with. Its transaction is ended before the Azure
            calls.
        infra: Azure clients to create the storage with.
        workspace_id: Id of the workspace.

    Returns:
        The workspace.

    Raises:
        WorkspaceNotFoundError: If the workspace doesn't exist or is being or has
            been deleted.
    """
    # populate_existing: a copy already in the session may be stale.
    workspace = await session.get(Workspace, workspace_id, populate_existing=True)
    if workspace is None or workspace.status != WorkspaceStatus.ACTIVE:
        raise WorkspaceNotFoundError(f"Workspace {workspace_id} not found.")
    # Ends the read: the connection goes back to the pool for the Azure calls.
    await session.commit()
    logger.info("Ensuring storage of workspace %s", workspace_id)

    name = workspace.storage_name
    try:
        await infra.blobs.ensure_container(name)
        await infra.sandboxes.ensure_volume(
            name, container_resource_id=infra.blobs.container_resource_id(name)
        )
    except BaseException:
        # A call that failed or was cancelled may still have recreated storage a
        # delete had already removed, and nothing would look at it again.
        try:
            await _undo_if_deleted(session, infra, workspace_id, name)
        except Exception:
            logger.exception("Couldn't clean up after workspace %s", workspace_id)
        raise
    if await _undo_if_deleted(session, infra, workspace_id, name):
        raise WorkspaceNotFoundError(f"Workspace {workspace_id} not found.")
    logger.info("Workspace %s storage is ready", workspace_id)
    return workspace


async def _undo_if_deleted(
    session: AsyncSession, infra: AzureInfra, workspace_id: uuid.UUID, name: str
) -> bool:
    status = await session.scalar(
        select(Workspace.status).where(Workspace.id == workspace_id)
    )
    await session.commit()
    if status == WorkspaceStatus.ACTIVE:
        # Any delete marks it later, so its deletes come after the calls above.
        return False
    logger.warning(
        "Workspace %s was deleted while its storage was ensured", workspace_id
    )
    # Shielded, so another cancellation can't stop it half-way; waited for only
    # so long, so a shutdown doesn't hang on Azure.
    cleanup = asyncio.create_task(_delete_storage_again(infra, name))
    _cleanups.add(cleanup)
    cleanup.add_done_callback(_cleanup_done)
    try:
        async with asyncio.timeout(CLEANUP_WAIT_S):
            await asyncio.shield(cleanup)
    except TimeoutError:
        logger.warning("Storage %s is still being deleted in the background", name)
    return True


def _cleanup_done(task: asyncio.Task[None]) -> None:
    _cleanups.discard(task)
    # Logged here too, for a clean-up nobody waits for any more.
    if not task.cancelled() and (exc := task.exception()) is not None:
        logger.error("Couldn't delete storage again", exc_info=exc)


async def _delete_storage_again(infra: AzureInfra, name: str) -> None:
    try:
        # The volume before the container, like delete_workspace.
        await infra.sandboxes.delete_volume(name)
    except VolumeInUseError:
        # Its sandboxes aren't deleted yet, so delete_workspace hasn't reached the
        # volume and will delete both itself.
        return
    await infra.blobs.delete_container(name)


async def delete_workspace(
    session: AsyncSession, infra: AzureInfra, *, workspace_id: uuid.UUID
) -> None:
    """Delete a workspace: its sandboxes, volume and files.

    The workspace is marked ``deleting`` and committed first, so users stop seeing
    it at once and ``ensure_workspace_storage`` refuses it. Then the cloud resources
    go, and it ends as ``deleted``; the row is kept. A call that fails part-way
    leaves it ``deleting``, and calling again finishes the job. The files are
    deleted for good.

    Args:
        session: Session to write with. It is committed.
        infra: Azure clients to delete with.
        workspace_id: Id of the workspace.

    Raises:
        WorkspaceNotFoundError: If the workspace doesn't exist or is already
            deleted.
        TimeoutError: If a sandbox or the volume still exists after the wait.
    """
    # An ensure_workspace_storage running meanwhile sees this status after its
    # Azure calls and deletes what it recreated, so no storage outlives the deletes.
    workspace = await session.scalar(
        update(Workspace)
        .where(
            Workspace.id == workspace_id,
            Workspace.status.in_([WorkspaceStatus.ACTIVE, WorkspaceStatus.DELETING]),
        )
        .values(status=WorkspaceStatus.DELETING)
        .returning(Workspace)
        .execution_options(populate_existing=True)
    )
    if workspace is None:
        raise WorkspaceNotFoundError(f"Workspace {workspace_id} not found.")
    await session.commit()
    logger.info("Deleting workspace %s", workspace_id)

    sandboxes = infra.sandboxes
    # Every sandbox, dead ones included: any of them blocks deleting the volume.
    refs = await sandboxes.list_sandboxes(labels=workspace.sandbox_labels)
    ids = {ref.id for ref in refs}
    logger.info("Workspace %s: deleting %d sandbox(es)", workspace_id, len(ids))
    for sandbox_id in ids:
        await sandboxes.delete_sandbox(sandbox_id)
    # The volume before the container: deleting a container under a live mount
    # loses writes silently.
    await sandboxes.delete_volume(workspace.storage_name)
    await infra.blobs.delete_container(workspace.storage_name)

    workspace.status = WorkspaceStatus.DELETED
    await session.commit()
    logger.info("Deleted workspace %s", workspace_id)


async def get_workspace(
    session: AsyncSession, *, workspace_id: uuid.UUID, user_id: uuid.UUID
) -> Workspace:
    """Fetch an active workspace owned by a user.

    Args:
        session: Session to read with.
        workspace_id: Id of the workspace.
        user_id: Id of the user who must own it.

    Returns:
        The workspace.

    Raises:
        WorkspaceNotFoundError: If it doesn't exist, belongs to another user, or is
            being or has been deleted.
    """
    logger.debug("Getting workspace %s for user %s", workspace_id, user_id)
    workspace = await session.scalar(
        select(Workspace).where(
            Workspace.id == workspace_id,
            Workspace.owner_id == user_id,
            Workspace.status == WorkspaceStatus.ACTIVE,
        )
    )
    if workspace is None:
        raise WorkspaceNotFoundError(f"Workspace {workspace_id} not found.")
    return workspace


async def list_workspaces(
    session: AsyncSession, *, user_id: uuid.UUID
) -> list[WorkspaceSummary]:
    """List a user's active workspaces, newest first.

    Each comes with its conversation, so the chat can be opened from the list.

    Args:
        session: Session to read with.
        user_id: Id of the user who owns them.

    Returns:
        The workspaces.
    """
    logger.debug("Listing workspaces of user %s", user_id)
    rows = await session.execute(
        select(Workspace.id, Conversation.id, Workspace.created_at)
        .join(Conversation, Conversation.workspace_id == Workspace.id)
        .where(
            Workspace.owner_id == user_id,
            Workspace.status == WorkspaceStatus.ACTIVE,
        )
        # Ids are UUIDv7, so they break ties in creation order.
        .order_by(Workspace.created_at.desc(), Workspace.id.desc())
    )
    return [
        WorkspaceSummary(
            id=workspace_id, conversation_id=conversation_id, created_at=created_at
        )
        for workspace_id, conversation_id, created_at in rows
    ]


async def list_files(
    session: AsyncSession,
    blobs: WorkspaceBlobStore,
    *,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    path: str = "",
) -> list[BlobEntry]:
    """List one folder of a user's workspace.

    Args:
        session: Session to read with.
        blobs: Workspace file store.
        workspace_id: Id of the workspace.
        user_id: Id of the user who must own it.
        path: Folder to list, relative to the workspace root; ``""`` or ``"/"``
            for the root.

    Returns:
        Folders first, then files, each sorted by name, with paths relative to
        ``path``. Empty if the folder is empty or doesn't exist.

    Raises:
        WorkspaceNotFoundError: If the workspace doesn't exist or belongs to
            another user.
        InvalidWorkspacePathError: If ``path`` is not a valid folder path.
    """
    logger.debug("Listing %r in workspace %s", path, workspace_id)
    workspace = await get_workspace(session, workspace_id=workspace_id, user_id=user_id)
    # Ends the read: the connection goes back to the pool for the Blob calls.
    await session.commit()
    entries = await blobs.list_dir(workspace.storage_name, normalize_dir_path(path))
    return sorted(entries, key=lambda entry: (entry.kind != "folder", entry.path))


async def create_upload_url(
    session: AsyncSession,
    blobs: WorkspaceBlobStore,
    *,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    path: str,
) -> SignedUrl:
    """Create a link to upload one file into a user's workspace.

    An existing file at ``path`` is overwritten; versioning keeps the old copy.

    Args:
        session: Session to read with.
        blobs: Workspace file store.
        workspace_id: Id of the workspace.
        user_id: Id of the user who must own it.
        path: File path relative to the workspace root.

    Returns:
        A PUT link valid for up to ``UPLOAD_URL_TTL``, with the headers to send.

    Raises:
        WorkspaceNotFoundError: If the workspace doesn't exist or belongs to
            another user.
        InvalidWorkspacePathError: If ``path`` is not a valid file path.
    """
    logger.info("Creating upload URL for %r in workspace %s", path, workspace_id)
    workspace = await get_workspace(session, workspace_id=workspace_id, user_id=user_id)
    # Ends the read: the connection goes back to the pool for the Blob calls.
    await session.commit()
    return await blobs.signed_url(
        workspace.storage_name,
        normalize_file_path(path),
        method="PUT",
        ttl=UPLOAD_URL_TTL,
    )


async def create_download_url(
    session: AsyncSession,
    blobs: WorkspaceBlobStore,
    *,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    path: str,
) -> SignedUrl:
    """Create a link to download one file from a user's workspace.

    Args:
        session: Session to read with.
        blobs: Workspace file store.
        workspace_id: Id of the workspace.
        user_id: Id of the user who must own it.
        path: File path relative to the workspace root.

    Returns:
        A GET link valid for up to ``DOWNLOAD_URL_TTL``.

    Raises:
        WorkspaceNotFoundError: If the workspace doesn't exist or belongs to
            another user.
        InvalidWorkspacePathError: If ``path`` is not a valid file path.
        WorkspaceFileNotFoundError: If no file exists at ``path``.
    """
    logger.debug("Creating download URL for %r in workspace %s", path, workspace_id)
    workspace = await get_workspace(session, workspace_id=workspace_id, user_id=user_id)
    path = normalize_file_path(path)
    # Ends the read: the connection goes back to the pool for the Blob calls.
    await session.commit()
    if not await blobs.exists(workspace.storage_name, path):
        raise WorkspaceFileNotFoundError(f"File {path!r} not found.")
    return await blobs.signed_url(
        workspace.storage_name, path, method="GET", ttl=DOWNLOAD_URL_TTL
    )

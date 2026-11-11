import logging
import uuid
from datetime import timedelta

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from core.infra.azure import AzureInfra
from core.infra.database.tables import Workspace, WorkspaceStatus
from core.infra.storage import BlobEntry, SignedUrl, WorkspaceBlobStore

from .errors import WorkspaceFileNotFoundError, WorkspaceNotFoundError
from .paths import normalize_dir_path, normalize_file_path

logger = logging.getLogger(__name__)

UPLOAD_URL_TTL = timedelta(minutes=15)
DOWNLOAD_URL_TTL = timedelta(minutes=5)


async def create_workspace(
    session: AsyncSession, infra: AzureInfra, *, owner_id: uuid.UUID
) -> Workspace:
    """Create a workspace with its storage and a Running sandbox mounting it.

    The row is committed before provisioning, so if provisioning fails the next
    ``provision_workspace`` call can finish it.

    Args:
        session: Session to write with. It is committed.
        infra: Azure clients to provision with.
        owner_id: Id of the user who will own the workspace.

    Returns:
        The workspace, with ``sandbox_id`` set.

    Raises:
        SandboxStartError: If the sandbox doesn't reach Running.
    """
    workspace = Workspace(owner_id=owner_id)
    session.add(workspace)
    await session.commit()
    logger.info("Created workspace %s for user %s", workspace.id, owner_id)
    return await provision_workspace(session, infra, workspace_id=workspace.id)


async def provision_workspace(
    session: AsyncSession, infra: AzureInfra, *, workspace_id: uuid.UUID
) -> Workspace:
    """Make sure a workspace has its container, volume and a Running sandbox.

    Idempotent: safe to call any number of times, concurrently, and after a crash.
    Concurrent calls for one workspace are serialised by a row lock, held for the
    Azure calls (about 2.5 s on create, one GET otherwise).

    Args:
        session: Session to write with. It is committed on success.
        infra: Azure clients to provision with.
        workspace_id: Id of the workspace.

    Returns:
        The workspace, with ``sandbox_id`` set to its Running sandbox.

    Raises:
        WorkspaceNotFoundError: If the workspace doesn't exist or is being or has
            been deleted.
        SandboxStartError: If the sandbox doesn't reach Running.
    """
    # populate_existing: a copy already in the session must not skip the lock.
    workspace = await session.get(
        Workspace, workspace_id, with_for_update=True, populate_existing=True
    )
    if workspace is None or workspace.status != WorkspaceStatus.ACTIVE:
        raise WorkspaceNotFoundError(f"Workspace {workspace_id} not found.")
    logger.info("Provisioning workspace %s", workspace_id)

    sandboxes = infra.sandboxes
    ref = await sandboxes.find_sandbox(
        sandbox_id=workspace.sandbox_id, labels=workspace.sandbox_labels
    )
    if ref is not None:
        # Azure refuses to delete a volume a sandbox references, so a found
        # sandbox means its container and volume exist.
        logger.info("Workspace %s: reusing sandbox %s", workspace_id, ref.id)
        ref = await sandboxes.ensure_running(ref.id)
    else:
        logger.info("Workspace %s: creating storage and sandbox", workspace_id)
        name = workspace.storage_name
        await infra.blobs.ensure_container(name)
        await sandboxes.ensure_volume(
            name, container_resource_id=infra.blobs.container_resource_id(name)
        )
        ref = await sandboxes.create_sandbox(
            volume_name=name, labels=workspace.sandbox_labels
        )

    workspace.sandbox_id = ref.id
    await session.commit()
    logger.info("Workspace %s is ready (sandbox=%s)", workspace_id, ref.id)
    return workspace


async def delete_workspace(
    session: AsyncSession, infra: AzureInfra, *, workspace_id: uuid.UUID
) -> None:
    """Delete a workspace: its sandboxes, volume and files.

    The workspace is marked ``deleting`` and committed first, so users stop seeing
    it at once and ``provision_workspace`` refuses it. Then the cloud resources go,
    and it ends as ``deleted``; the row is kept. A call that fails part-way leaves
    it ``deleting``, and calling again finishes the job. The files are deleted for
    good.

    Args:
        session: Session to write with. It is committed.
        infra: Azure clients to delete with.
        workspace_id: Id of the workspace.

    Raises:
        WorkspaceNotFoundError: If the workspace doesn't exist or is already
            deleted.
        TimeoutError: If a sandbox or the volume still exists after the wait.
    """
    # The UPDATE waits out a provision_workspace holding the row, so a sandbox it
    # is creating is committed before the listing below can miss it.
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
    if workspace.sandbox_id is not None:
        ids.add(workspace.sandbox_id)
    logger.info("Workspace %s: deleting %d sandbox(es)", workspace_id, len(ids))
    for sandbox_id in ids:
        await sandboxes.delete_sandbox(sandbox_id)
    # The volume before the container: deleting a container under a live mount
    # loses writes silently.
    await sandboxes.delete_volume(workspace.storage_name)
    await infra.blobs.delete_container(workspace.storage_name)

    workspace.status = WorkspaceStatus.DELETED
    workspace.sandbox_id = None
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
    if not await blobs.exists(workspace.storage_name, path):
        raise WorkspaceFileNotFoundError(f"File {path!r} not found.")
    return await blobs.signed_url(
        workspace.storage_name, path, method="GET", ttl=DOWNLOAD_URL_TTL
    )

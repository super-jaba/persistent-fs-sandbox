import asyncio
import contextlib
from datetime import UTC, datetime, timedelta
from typing import Literal

from azure.core.exceptions import ResourceExistsError, ResourceNotFoundError
from azure.storage.blob import (
    BlobProperties,
    BlobSasPermissions,
    UserDelegationKey,
    generate_blob_sas,
)
from azure.storage.blob.aio import BlobPrefix, BlobServiceClient

from .models import BlobEntry, SignedUrl

# A user delegation key is requested for this long and replaced once less than
# KEY_REFRESH_MARGIN remains, so a new link can always last at least that long.
KEY_LIFETIME = timedelta(hours=1)
KEY_REFRESH_MARGIN = timedelta(minutes=10)
# Tolerates clock skew between this host and Azure.
KEY_START_SKEW = timedelta(minutes=5)


class WorkspaceBlobStore:
    """Blob containers that hold workspace files.

    Wraps Azure Blob only: every method takes the container name from the caller
    and never invents one. Signed links use a user delegation key, so no account
    key is needed; the credential must hold Storage Blob Data Contributor.

    Example::

        async with open_azure_infra(config) as infra:
            await infra.blobs.ensure_container("ws-7f3a")
            link = await infra.blobs.signed_url(
                "ws-7f3a", "reports/q3.xlsx", method="PUT", ttl=timedelta(minutes=15)
            )
            # client: PUT link.url with link.headers and the file body
    """

    def __init__(self, blobs: BlobServiceClient, *, storage_account_id: str) -> None:
        """Wrap an open blob service client.

        Args:
            blobs: Async client for the workspace storage account. The caller owns
                it and closes it.
            storage_account_id: ARM resource ID of the same account (the
                ``workspaceStorageId`` deployment output).
        """
        self._blobs = blobs
        self._storage_account_id = storage_account_id
        self._key: UserDelegationKey | None = None
        self._key_expiry: datetime | None = None
        self._key_lock = asyncio.Lock()

    def container_resource_id(self, container: str) -> str:
        """Return a container's ARM resource ID, as ``AzureBlobByo`` volumes expect.

        Args:
            container: Container name.

        Returns:
            ``<storage account id>/blobServices/default/containers/<container>``.
        """
        return f"{self._storage_account_id}/blobServices/default/containers/{container}"

    async def ensure_container(self, container: str) -> None:
        """Create a container if it doesn't exist yet.

        Args:
            container: Container name (3-63 lowercase letters, digits and hyphens).
        """
        with contextlib.suppress(ResourceExistsError):
            await self._blobs.create_container(container)

    async def delete_container(self, container: str) -> None:
        """Delete a container and every blob in it; a missing container is fine.

        Delete the sandbox volume that points at the container first. Deleting a
        container under a live mount fails silently: the sandbox keeps reading from
        cache and its writes report success but are lost.

        A container Azure is still deleting counts as deleted, so a repeated call
        right after one that succeeded doesn't fail.

        Args:
            container: Container name.
        """
        try:
            await self._blobs.delete_container(container)
        except ResourceNotFoundError:
            pass
        except ResourceExistsError as exc:
            # The storage SDK sets error_code at runtime; it isn't declared.
            if getattr(exc, "error_code", None) != "ContainerBeingDeleted":
                raise

    async def list_dir(self, container: str, prefix: str = "") -> list[BlobEntry]:
        """List one directory level of a container.

        Args:
            container: Container name.
            prefix: Directory to list, relative to the container root, e.g.
                ``"reports"`` or ``"reports/"``. Empty lists the root.

        Returns:
            Folders and files directly under ``prefix``, in the order Blob returns
            them, with paths relative to ``prefix``. Folder marker blobs, which a
            sandbox writes on ``mkdir``, are listed as folders, once each.
        """
        if prefix and not prefix.endswith("/"):
            prefix += "/"
        client = self._blobs.get_container_client(container)
        entries: list[BlobEntry] = []
        folders: set[str] = set()
        async for item in client.walk_blobs(
            name_starts_with=prefix or None, delimiter="/", include=["metadata"]
        ):
            name = item.name.removeprefix(prefix)
            if isinstance(item, BlobPrefix) or _is_folder_marker(item):
                # A folder with files has both a marker and a prefix; an empty one
                # has only the marker.
                name = name.rstrip("/")
                if name not in folders:
                    folders.add(name)
                    entries.append(
                        BlobEntry(path=name, kind="folder", size=None, modified_at=None)
                    )
            elif isinstance(item, BlobProperties):
                entries.append(
                    BlobEntry(
                        path=name,
                        kind="file",
                        size=item.size,
                        modified_at=item.last_modified,
                    )
                )
        return entries

    async def exists(self, container: str, path: str) -> bool:
        """Check whether a blob exists.

        Args:
            container: Container name.
            path: Blob path relative to the container root.

        Returns:
            True if the blob exists.
        """
        return await self._blobs.get_blob_client(container, path).exists()

    async def signed_url(
        self,
        container: str,
        path: str,
        *,
        method: Literal["GET", "PUT"],
        ttl: timedelta,
    ) -> SignedUrl:
        """Create a link a client uses to download or upload one blob directly.

        Args:
            container: Container name.
            path: Blob path relative to the container root.
            method: ``"GET"`` grants read; ``"PUT"`` grants create and write.
            ttl: How long the link should stay valid. Capped by the expiry of the
                cached user delegation key, so at least 10 minutes are always
                available but up to an hour may not be.

        Returns:
            The signed link, the headers to send with it and its actual expiry.
        """
        key, key_expiry = await self._delegation_key()
        expires_at = min(datetime.now(UTC) + ttl, key_expiry)
        permission = (
            BlobSasPermissions(read=True)
            if method == "GET"
            else BlobSasPermissions(create=True, write=True)
        )
        sas = generate_blob_sas(
            account_name=self._blobs.account_name,
            container_name=container,
            blob_name=path,
            user_delegation_key=key,
            permission=permission,
            expiry=expires_at,
        )
        url = f"{self._blobs.get_blob_client(container, path).url}?{sas}"
        headers = {"x-ms-blob-type": "BlockBlob"} if method == "PUT" else {}
        return SignedUrl(url=url, method=method, headers=headers, expires_at=expires_at)

    async def _delegation_key(self) -> tuple[UserDelegationKey, datetime]:
        async with self._key_lock:
            now = datetime.now(UTC)
            if (
                self._key is None
                or self._key_expiry is None
                or self._key_expiry - now < KEY_REFRESH_MARGIN
            ):
                key = await self._blobs.get_user_delegation_key(
                    key_start_time=now - KEY_START_SKEW,
                    key_expiry_time=now + KEY_LIFETIME,
                )
                self._key = key
                self._key_expiry = (
                    datetime.fromisoformat(key.signed_expiry)
                    if key.signed_expiry
                    else now + KEY_LIFETIME
                )
            return self._key, self._key_expiry


def _is_folder_marker(item: object) -> bool:
    # The sandbox volume (blobfuse) creates a directory as an empty blob with
    # metadata hdi_isfolder=true.
    if not isinstance(item, BlobProperties):
        return False
    metadata = item.metadata or {}
    return any(
        key.lower() == "hdi_isfolder" and value.lower() == "true"
        for key, value in metadata.items()
    )

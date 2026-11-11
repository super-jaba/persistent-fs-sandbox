import contextlib

from azure.core.exceptions import ResourceExistsError, ResourceNotFoundError
from azure.storage.blob.aio import BlobServiceClient


class TranscriptBlobStore:
    """The blob container for transcript entries too large to keep in Postgres.

    Wraps Azure Blob only: callers choose the paths. Blobs are written whole and
    overwritten, so writing the same path twice is safe.

    Example::

        async with open_azure_infra(config) as infra:
            await infra.transcripts.put("0f8f.../9b1c....json", payload)
            payload = await infra.transcripts.get("0f8f.../9b1c....json")
    """

    def __init__(self, blobs: BlobServiceClient, *, container: str) -> None:
        """Wrap an open blob service client.

        Args:
            blobs: Async client for the storage account. The caller owns it and
                closes it.
            container: Name of the transcripts container. It is created on the
                first write if it doesn't exist.
        """
        self._container = blobs.get_container_client(container)

    async def put(self, path: str, data: bytes) -> None:
        """Write a blob, replacing any blob already at the path.

        Args:
            path: Blob path relative to the container root.
            data: Contents to store.
        """
        blob = self._container.get_blob_client(path)
        try:
            await blob.upload_blob(data, overwrite=True)
        except ResourceNotFoundError as exc:
            # The storage SDK sets error_code at runtime; it isn't declared.
            if getattr(exc, "error_code", None) != "ContainerNotFound":
                raise
            await self._ensure_container()
            await blob.upload_blob(data, overwrite=True)

    async def get(self, path: str) -> bytes:
        """Read a whole blob.

        Args:
            path: Blob path relative to the container root.

        Returns:
            The blob's contents.

        Raises:
            ResourceNotFoundError: If no blob exists at ``path``.
        """
        stream = await self._container.get_blob_client(path).download_blob()
        return await stream.readall()

    async def _ensure_container(self) -> None:
        with contextlib.suppress(ResourceExistsError):
            await self._container.create_container()

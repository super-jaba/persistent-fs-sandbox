from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass

from azure.containerapps.sandbox import endpoint_for_region
from azure.containerapps.sandbox.aio import SandboxGroupClient
from azure.identity.aio import DefaultAzureCredential
from azure.storage.blob.aio import BlobServiceClient

from core.infra.sandboxes import AzureSandboxes, SandboxSpec
from core.infra.storage import TranscriptBlobStore, WorkspaceBlobStore

from .config import AzureConfig


@dataclass(frozen=True)
class AzureInfra:
    """The Azure wrappers of one process, sharing one credential.

    Attributes:
        blobs: Workspace containers, listings and signed links.
        transcripts: Transcript entries too large to keep in Postgres.
        sandboxes: Sandboxes and the volumes they mount.
    """

    blobs: WorkspaceBlobStore
    transcripts: TranscriptBlobStore
    sandboxes: AzureSandboxes


@asynccontextmanager
async def open_azure_infra(config: AzureConfig) -> AsyncGenerator[AzureInfra]:
    """Open the Azure clients and close them when the block exits.

    Uses one ``DefaultAzureCredential`` for both clients. Locally it resolves to
    ``az login``; in Azure, set ``AZURE_CLIENT_ID`` to pick the managed identity.
    Open it once per process (API lifespan, worker startup).

    Args:
        config: Account, sandbox group and identity to use.

    Returns:
        The ``async with`` block receives an ``AzureInfra`` whose clients stay open
        until the block exits.

    Example::

        @asynccontextmanager
        async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
            async with open_azure_infra(settings.AZURE) as infra:
                app.state.azure = infra
                yield
    """
    async with (
        DefaultAzureCredential() as credential,
        BlobServiceClient(
            f"https://{config.STORAGE_ACCOUNT}.blob.core.windows.net", credential
        ) as blobs,
        SandboxGroupClient(
            endpoint_for_region(config.SANDBOX_REGION),
            credential,
            subscription_id=config.SUBSCRIPTION_ID,
            resource_group=config.SANDBOX_RESOURCE_GROUP,
            sandbox_group=config.SANDBOX_GROUP,
        ) as sandbox_group,
    ):
        yield AzureInfra(
            blobs=WorkspaceBlobStore(
                blobs, storage_account_id=config.STORAGE_ACCOUNT_ID
            ),
            transcripts=TranscriptBlobStore(
                blobs, container=config.TRANSCRIPTS_CONTAINER
            ),
            sandboxes=AzureSandboxes(
                sandbox_group,
                spec=SandboxSpec(
                    disk=config.SANDBOX_DISK,
                    # Bicep passes "" when no disk image is deployed yet.
                    disk_image_id=config.SANDBOX_DISK_IMAGE_ID or None,
                    cpu=config.SANDBOX_CPU,
                    memory=config.SANDBOX_MEMORY,
                ),
                volume_identity_id=config.SANDBOX_VOLUME_IDENTITY_ID,
            ),
        )

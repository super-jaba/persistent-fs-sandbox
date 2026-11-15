from pydantic import BaseModel


class AzureConfig(BaseModel):
    """Where the workspace storage and sandboxes live in Azure.

    Core never reads env vars for this: apps fill it from their own settings.
    ``make infra-outputs`` prints the values for the API's ``.env``.

    Attributes:
        SUBSCRIPTION_ID: Azure subscription ID.
        STORAGE_ACCOUNT: Workspace storage account name (``workspaceStorageName``
            deployment output).
        STORAGE_ACCOUNT_ID: ARM resource ID of that account
            (``workspaceStorageId`` output).
        TRANSCRIPTS_CONTAINER: Container in the same account for transcript
            entries too large to keep in Postgres.
        SANDBOX_RESOURCE_GROUP: Resource group of the sandbox group, e.g.
            ``slot-h-rg3``.
        SANDBOX_GROUP: Sandbox group name, e.g. ``sbg-agents-h``.
        SANDBOX_REGION: Region of the sandbox group's data-plane endpoint.
        SANDBOX_VOLUME_IDENTITY_ID: Resource ID of the user-assigned identity the
            group mounts volumes with (``sandboxIdentityId`` output).
        SANDBOX_DISK: Public disk image for new sandboxes when
            ``SANDBOX_DISK_IMAGE_ID`` is unset.
        SANDBOX_DISK_IMAGE_ID: Id of the disk image turn sandboxes boot from
            (``make sandbox-disk-image`` prints it). Empty or None falls back to
            ``SANDBOX_DISK``, which has no turn runner.
        SANDBOX_CPU: CPU per turn sandbox, in millicores (``"1000m"`` is one core).
            The default is the XL tier; a smaller one fits more sandboxes in the
            group's core quota, e.g. for a load test.
        SANDBOX_MEMORY: Memory per turn sandbox, e.g. ``"2048Mi"``. Keep it on the
            same tier as ``SANDBOX_CPU``.
    """

    SUBSCRIPTION_ID: str
    STORAGE_ACCOUNT: str
    STORAGE_ACCOUNT_ID: str
    TRANSCRIPTS_CONTAINER: str = "transcripts"
    SANDBOX_RESOURCE_GROUP: str
    SANDBOX_GROUP: str
    SANDBOX_REGION: str = "eastus2"
    SANDBOX_VOLUME_IDENTITY_ID: str
    SANDBOX_DISK: str = "ubuntu"
    SANDBOX_DISK_IMAGE_ID: str | None = None
    SANDBOX_CPU: str = "4000m"
    SANDBOX_MEMORY: str = "8192Mi"

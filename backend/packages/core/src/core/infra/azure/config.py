from pydantic import BaseModel


class AzureConfig(BaseModel):
    """Where the workspace storage and sandboxes live in Azure.

    Core never reads env vars for this: apps fill it from their own settings.
    ``make infra-outputs`` prints the values for the API's ``.env``.

    Attributes:
        subscription_id: Azure subscription ID.
        storage_account: Workspace storage account name (``workspaceStorageName``
            deployment output).
        storage_account_id: ARM resource ID of that account
            (``workspaceStorageId`` output).
        sandbox_resource_group: Resource group of the sandbox group, e.g.
            ``slot-h-rg3``.
        sandbox_group: Sandbox group name, e.g. ``sbg-agents-h``.
        sandbox_region: Region of the sandbox group's data-plane endpoint.
        sandbox_volume_identity_id: Resource ID of the user-assigned identity the
            group mounts volumes with (``sandboxIdentityId`` output).
        sandbox_disk: Public disk image for new sandboxes, until the agent image
            exists.
    """

    subscription_id: str
    storage_account: str
    storage_account_id: str
    sandbox_resource_group: str
    sandbox_group: str
    sandbox_region: str = "eastus2"
    sandbox_volume_identity_id: str
    sandbox_disk: str = "ubuntu"

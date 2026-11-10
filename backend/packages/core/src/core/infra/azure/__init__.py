"""Azure clients for workspace storage and sandboxes, opened once per process."""

from .client import AzureInfra, open_azure_infra
from .config import AzureConfig

__all__ = ["AzureConfig", "AzureInfra", "open_azure_infra"]

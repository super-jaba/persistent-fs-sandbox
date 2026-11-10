"""Agent sandboxes on Azure Container Apps, with workspace volumes mounted."""

from .azure import AzureSandboxes
from .models import SandboxRef, SandboxSpec

__all__ = ["AzureSandboxes", "SandboxRef", "SandboxSpec"]

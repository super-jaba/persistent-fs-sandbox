"""Agent sandboxes on Azure Container Apps, with workspace volumes mounted."""

from .azure import AzureSandboxes
from .models import ExecResult, SandboxRef, SandboxSpec

__all__ = ["AzureSandboxes", "ExecResult", "SandboxRef", "SandboxSpec"]

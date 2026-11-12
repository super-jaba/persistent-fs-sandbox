"""Agent sandboxes on Azure Container Apps, with workspace volumes mounted."""

from .azure import AzureSandboxes
from .egress import build_egress_policy
from .models import ExecResult, SandboxRef, SandboxSpec

__all__ = [
    "AzureSandboxes",
    "ExecResult",
    "SandboxRef",
    "SandboxSpec",
    "build_egress_policy",
]

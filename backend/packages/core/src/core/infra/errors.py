"""Errors raised by the infra wrappers.

Infra converts the Azure exceptions it understands into these. Anything else
propagates unchanged.
"""


class InfraError(Exception):
    """Base class for errors raised by ``core.infra`` wrappers."""


class VolumeInUseError(InfraError):
    """Raised when deleting a sandbox volume that a sandbox still references.

    Azure refuses (409 ``GlobalVolumeInUse``) while any sandbox, running or
    stopped, mounts the volume. Delete those sandboxes first.
    """


class SandboxStartError(InfraError):
    """Raised when a sandbox fails to reach Running: create failed, it entered a
    terminal state, or waiting timed out."""

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class SandboxRef:
    """A sandbox as seen by infra: its id, state, labels and age.

    Attributes:
        id: Sandbox ID within the sandbox group.
        state: Azure state, e.g. ``"Running"``, ``"Creating"``, ``"Failed"``.
        labels: Labels set at creation, used to find the sandbox again.
        created_at: When Azure created it; None if Azure didn't say.
    """

    id: str
    state: str
    labels: dict[str, str]
    created_at: datetime | None = None


@dataclass(frozen=True)
class SandboxSpec:
    """How new sandboxes are created.

    Attributes:
        disk: Public disk image name, used when ``disk_image_id`` is None.
        disk_image_id: Private disk image ID; takes precedence over ``disk``.
        cpu: CPU per sandbox. XL tier: one 6 GB agent session per sandbox.
        memory: Memory per sandbox.
        mount_path: Where the workspace volume is mounted.
        auto_suspend_seconds: Idle time before Azure suspends the sandbox. The SDK
            always sends an auto-suspend policy, so the default (a week) keeps
            suspension effectively off.
    """

    disk: str = "ubuntu"
    disk_image_id: str | None = None
    cpu: str = "4000m"
    memory: str = "8192Mi"
    mount_path: str = "/workspace"
    auto_suspend_seconds: int = 7 * 24 * 3600


@dataclass(frozen=True)
class ExecResult:
    """The outcome of a shell command run in a sandbox.

    Attributes:
        exit_code: Exit status of the command.
        stdout: Everything the command wrote to standard output.
        stderr: Everything the command wrote to standard error.
    """

    exit_code: int
    stdout: str
    stderr: str

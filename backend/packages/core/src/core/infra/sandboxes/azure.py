import asyncio
import re
from collections.abc import Mapping
from datetime import UTC, datetime

from azure.containerapps.sandbox import (
    AzureBlobByoManagedIdentityAuth,
    EgressPolicy,
    Sandbox,
    SandboxGroupIdentitySelector,
    SandboxVolume,
)
from azure.containerapps.sandbox.aio import SandboxClient, SandboxGroupClient
from azure.core.exceptions import HttpResponseError, ResourceNotFoundError
from azure.core.polling import AsyncLROPoller

from core.infra.errors import SandboxStartError, VolumeInUseError

from .models import ExecResult, SandboxRef, SandboxSpec
from .throttle import SandboxThrottle

# A sandbox with a BYO volume is normally Running in about 2.5 s.
START_TIMEOUT_SECONDS = 300
# Deleting a volume took about 15 s to reach 404 in the experiment.
DELETE_TIMEOUT_SECONDS = 300
# How often a create is polled: a sandbox is usually Running in about 2.5 s.
START_POLL_SECONDS = 1
# How often a delete is polled, as the SDK's own delete poller did; a sandbox is
# usually gone in about 3 s.
DELETE_POLL_SECONDS = 3
# Sandboxes in these states are never reused.
DEAD_STATES = frozenset({"failed", "deleting"})


class AzureSandboxes:
    """Sandboxes in one ACA sandbox group, and the blob volumes they mount.

    Wraps the Azure SDK only: callers choose volume names and labels. A volume is
    an ``AzureBlobByo`` volume over one workspace container, mounted through the
    group's user-assigned identity. Every call goes through one ``SandboxThrottle``
    (rate limit, retries on 429); the polls inside the SDK's waits don't.

    Example::

        async with open_azure_infra(config) as infra:
            container_id = infra.blobs.container_resource_id("ws-7f3a")
            await infra.sandboxes.ensure_volume(
                "ws-7f3a", container_resource_id=container_id
            )
            ref = await infra.sandboxes.find_sandbox(
                sandbox_id=None, labels={"workspace": "7f3a"}
            )
            if ref is None:
                ref = await infra.sandboxes.create_sandbox(
                    volume_name="ws-7f3a", labels={"workspace": "7f3a"}
                )
            else:
                ref = await infra.sandboxes.ensure_running(ref.id)
            result = await infra.sandboxes.exec(ref.id, "ls -la /workspace")
    """

    def __init__(
        self,
        client: SandboxGroupClient,
        *,
        spec: SandboxSpec,
        volume_identity_id: str,
        throttle: SandboxThrottle | None = None,
    ) -> None:
        """Wrap an open sandbox group client.

        Args:
            client: Async client for the sandbox group. The caller owns it and
                closes it.
            spec: Image, size and mount path for new sandboxes.
            volume_identity_id: Resource ID of the user-assigned identity attached
                to the group that may read and write the workspace containers.
            throttle: Paces the calls; a new one with the default rate if None.
        """
        self._client = client
        self._spec = spec
        self._volume_identity_id = volume_identity_id
        self._throttle = throttle or SandboxThrottle()

    async def ensure_volume(self, name: str, *, container_resource_id: str) -> None:
        """Create a blob volume over a container if it doesn't exist yet.

        Args:
            name: Volume name within the sandbox group.
            container_resource_id: ARM ID of the blob container, from
                ``WorkspaceBlobStore.container_resource_id``.
        """
        try:
            await self._throttle.call(lambda: self._client.get_volume(name))
            return
        except ResourceNotFoundError:
            pass
        auth = AzureBlobByoManagedIdentityAuth(
            identity=SandboxGroupIdentitySelector(
                kind="UserAssigned", resource_id=self._volume_identity_id
            )
        )
        try:
            await self._throttle.call(
                lambda: self._client.create_volume(
                    name,
                    type="AzureBlobByo",
                    storage_container_resource_id=container_resource_id,
                    auth=auth,
                )
            )
        except HttpResponseError as exc:
            # The SDK has no mapping for 409: another caller created it first.
            if exc.status_code != 409:
                raise

    async def delete_volume(self, name: str) -> None:
        """Delete a volume and wait until it is gone; a missing volume is fine.

        The container and its blobs are untouched. Recreating the volume over the
        same container shows the same files.

        Args:
            name: Volume name within the sandbox group.

        Raises:
            VolumeInUseError: If any sandbox, running or stopped, still mounts it.
            TimeoutError: If the volume still exists after the wait.
        """
        try:
            poller = await self._throttle.call(
                lambda: self._client.begin_delete_volume(
                    name, polling_timeout=DELETE_TIMEOUT_SECONDS
                )
            )
        except ResourceNotFoundError:
            return
        except HttpResponseError as exc:
            code = exc.error.code if exc.error else None
            if exc.status_code == 409 and code in (None, "GlobalVolumeInUse"):
                raise VolumeInUseError(f"Volume {name!r} is used by a sandbox") from exc
            raise
        await poller.result()

    async def find_sandbox(
        self, *, sandbox_id: str | None, labels: Mapping[str, str]
    ) -> SandboxRef | None:
        """Find a usable sandbox, by ID first and then by labels.

        Args:
            sandbox_id: ID remembered from an earlier ``create_sandbox``, if any.
            labels: Labels the sandbox was created with; all must match.

        Returns:
            The sandbox, which may still be Creating, or None if there is none.
            Sandboxes that are Failed or Deleting are skipped.
        """
        if sandbox_id is not None:
            try:
                sandbox = await self._throttle.call(
                    lambda: self._client.get_sandbox(sandbox_id)
                )
            except ResourceNotFoundError:
                pass
            else:
                if not _is_dead(sandbox):
                    return _to_ref(sandbox)
        for sandbox in await self._list(labels):
            if not _is_dead(sandbox):
                return _to_ref(sandbox)
        return None

    async def list_sandboxes(self, *, labels: Mapping[str, str]) -> list[SandboxRef]:
        """List every sandbox with these labels, in any state.

        Unlike ``find_sandbox`` this includes Failed and Deleting sandboxes, which
        still keep their volume from being deleted.

        Args:
            labels: Labels the sandboxes were created with; all must match.

        Returns:
            The matching sandboxes.
        """
        return [_to_ref(sandbox) for sandbox in await self._list(labels)]

    async def create_sandbox(
        self,
        *,
        volume_name: str,
        labels: Mapping[str, str],
        environment: Mapping[str, str] | None = None,
        egress_policy: EgressPolicy | None = None,
    ) -> SandboxRef:
        """Create a sandbox with a volume mounted and wait until it is Running.

        Args:
            volume_name: Volume to mount at ``spec.mount_path``; create it first
                with ``ensure_volume``.
            labels: Labels to find the sandbox by later.
            environment: Env vars of the sandbox. Never put secrets here: the
                agent can read them.
            egress_policy: Outbound traffic rules (``build_egress_policy``). None
                leaves the group's default, which allows everything.

        Returns:
            The Running sandbox.

        Raises:
            SandboxStartError: If the sandbox fails or isn't Running in time.
            HttpResponseError: If Azure refuses the create, e.g. 400 when a secret
                the egress policy references doesn't exist in the group.
        """
        try:
            poller = await self._begin_create(
                volume_name=volume_name,
                labels=labels,
                environment=environment,
                egress_policy=egress_policy,
            )
            sandbox_client = await poller.result()
            sandbox = await self._throttle.call(sandbox_client.get)
        except (TimeoutError, RuntimeError) as exc:
            raise SandboxStartError(str(exc)) from exc
        return _to_ref(sandbox)

    async def begin_create_sandbox(
        self,
        *,
        volume_name: str,
        labels: Mapping[str, str],
        environment: Mapping[str, str] | None = None,
        egress_policy: EgressPolicy | None = None,
    ) -> None:
        """Start creating a sandbox like ``create_sandbox``, without waiting.

        Returns once Azure has accepted the create: from then on the sandbox is
        listed (``Creating`` at first) under its labels, so give it labels that
        find it alone. ``ensure_running`` waits until it is Running.

        Args:
            volume_name: Volume to mount at ``spec.mount_path``; create it first
                with ``ensure_volume``.
            labels: Labels to find the sandbox by later.
            environment: Env vars of the sandbox. Never put secrets here: the
                agent can read them.
            egress_policy: Outbound traffic rules (``build_egress_policy``). None
                leaves the group's default, which allows everything.

        Raises:
            HttpResponseError: If Azure refuses the create.
        """
        await self._begin_create(
            volume_name=volume_name,
            labels=labels,
            environment=environment,
            egress_policy=egress_policy,
        )

    async def ensure_running(self, sandbox_id: str) -> SandboxRef:
        """Bring a found sandbox to Running, resuming it if it is stopped.

        A sandbox that is Creating or Resuming is waited for; one that is Stopped
        or Suspended (e.g. by the auto-suspend timeout) is resumed first. A Running
        sandbox costs one GET.

        Args:
            sandbox_id: Sandbox ID.

        Returns:
            The Running sandbox.

        Raises:
            SandboxStartError: If the sandbox is Failed, Deleting or administratively
                disabled, or isn't Running in time.
        """
        sandbox_client = self._client.get_sandbox_client(sandbox_id)
        try:
            sandbox = await self._throttle.call(sandbox_client.get)
            state = (sandbox.state or "").lower()
            if state in ("creating", "resuming"):
                sandbox = await sandbox_client.wait_for_running(
                    timeout=START_TIMEOUT_SECONDS
                )
            elif state != "running":
                # Resumes Stopped/Suspended; raises RuntimeError if disabled or
                # terminal.
                await sandbox_client.ensure_running(timeout=START_TIMEOUT_SECONDS)
                sandbox = await sandbox_client.get()
        except (TimeoutError, RuntimeError) as exc:
            raise SandboxStartError(str(exc)) from exc
        return _to_ref(sandbox)

    async def exec(self, sandbox_id: str, command: str) -> ExecResult:
        """Run a shell command in a Running sandbox and wait for it to finish.

        Never interpolate untrusted input into ``command``; quote arguments with
        ``shlex.quote``.

        Args:
            sandbox_id: Sandbox ID.
            command: Shell command line, run from the sandbox's default directory.

        Returns:
            The command's exit code and output.
        """
        sandbox_client = self._client.get_sandbox_client(sandbox_id)
        result = await self._throttle.call(lambda: sandbox_client.exec(command))
        return ExecResult(
            exit_code=result.exit_code, stdout=result.stdout, stderr=result.stderr
        )

    async def write_file(
        self, sandbox_id: str, path: str, data: str | bytes, *, mode: int | None = None
    ) -> None:
        """Write a file to a Running sandbox's local disk, creating its directories.

        The file is always owned by root, whatever user ``exec`` runs as, and the
        sandbox's umask (022) applies to ``mode``.

        Args:
            sandbox_id: Sandbox ID.
            path: Absolute path inside the sandbox.
            data: File contents; str is written as UTF-8.
            mode: Permission bits, e.g. ``0o644``; the service's default (0644) if
                None.
        """
        # The service parses the mode as a decimal integer: "0600" gives 0o1130.
        query_mode = None if mode is None else str(mode)
        sandbox_client = self._client.get_sandbox_client(sandbox_id)
        await self._throttle.call(
            lambda: sandbox_client.write_file(path, data, mode=query_mode)
        )

    async def delete_sandbox(self, sandbox_id: str) -> None:
        """Delete a sandbox and wait until it is gone; a missing sandbox is fine.

        Safe while someone else is deleting the same sandbox: it then waits for
        that delete to finish instead of failing.

        Args:
            sandbox_id: Sandbox ID.

        Raises:
            TimeoutError: If the sandbox still exists after the wait.
        """
        async with asyncio.timeout(DELETE_TIMEOUT_SECONDS):
            if not await self._start_delete(sandbox_id):
                return
            while True:
                await asyncio.sleep(DELETE_POLL_SECONDS)
                state = await self._state(sandbox_id)
                if state is None:
                    return
                # Not Deleting: Azure refused the delete (409) while the sandbox
                # was busy, so ask again.
                if state != "deleting" and not await self._start_delete(sandbox_id):
                    return

    async def begin_delete_sandbox(self, sandbox_id: str) -> None:
        """Start deleting a sandbox without waiting.

        A missing sandbox is fine, and so is one someone else is already
        deleting. The delete carries on in Azure after this returns; list the
        sandboxes later to see whether it is gone, and call this again for any
        that are still there and not Deleting.

        Args:
            sandbox_id: Sandbox ID.
        """
        await self._start_delete(sandbox_id)

    async def _begin_create(
        self,
        *,
        volume_name: str,
        labels: Mapping[str, str],
        environment: Mapping[str, str] | None,
        egress_policy: EgressPolicy | None,
    ) -> AsyncLROPoller[SandboxClient]:
        """Send the create; the poller waits until the sandbox is Running."""
        spec = self._spec
        # Never pass snapshot_id: the SDK rejects volumes with it.
        return await self._throttle.call(
            lambda: self._client.begin_create_sandbox(
                # Exactly one source: our disk image, else the public disk.
                disk=None if spec.disk_image_id else spec.disk,
                disk_id=spec.disk_image_id,
                cpu=spec.cpu,
                memory=spec.memory,
                auto_suspend_seconds=spec.auto_suspend_seconds,
                labels=dict(labels),
                environment=dict(environment) if environment else None,
                egress_policy=egress_policy,
                volumes=[
                    SandboxVolume(volume_name=volume_name, mountpoint=spec.mount_path)
                ],
                polling_timeout=START_TIMEOUT_SECONDS,
                polling_interval=START_POLL_SECONDS,
            )
        )

    async def _start_delete(self, sandbox_id: str) -> bool:
        """Send a delete; return False if the sandbox is already gone."""
        sandbox_client = self._client.get_sandbox_client(sandbox_id)
        try:
            await self._throttle.call(sandbox_client.delete)
        except ResourceNotFoundError:
            return False
        except HttpResponseError as exc:
            # 409 while another delete of it is in progress, or while it is busy
            # (e.g. still starting): the caller checks later whether it is gone.
            if exc.status_code != 409:
                raise
        return True

    async def _state(self, sandbox_id: str) -> str | None:
        """Return a sandbox's state in lower case, or None if it is gone."""
        sandbox_client = self._client.get_sandbox_client(sandbox_id)
        try:
            sandbox = await self._throttle.call(sandbox_client.get)
        except ResourceNotFoundError:
            return None
        return (sandbox.state or "").lower()

    async def _list(self, labels: Mapping[str, str]) -> list[Sandbox]:
        async def page() -> list[Sandbox]:
            return [s async for s in self._client.list_sandboxes(labels=dict(labels))]

        return await self._throttle.call(page)


def _is_dead(sandbox: Sandbox) -> bool:
    return (sandbox.state or "").lower() in DEAD_STATES


def _to_ref(sandbox: Sandbox) -> SandboxRef:
    return SandboxRef(
        id=sandbox.id,
        state=sandbox.state or "",
        labels=dict(sandbox.labels),
        created_at=_parse_time(sandbox.created_at),
    )


def _parse_time(value: str | None) -> datetime | None:
    """Parse an ISO 8601 time from Azure; None if absent or unreadable."""
    if not value:
        return None
    # Azure may send 7 fractional digits; Python reads at most 6.
    value = re.sub(r"(\.\d{6})\d+", r"\1", value)
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)

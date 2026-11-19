import asyncio
import logging
import shlex
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TypedDict
from urllib.parse import urlsplit

from azure.containerapps.sandbox import EgressPolicy
from pydantic import SecretStr
from redis.asyncio import Redis

from agent_protocol import DEFAULT_MODEL, TurnSpec
from core.infra.azure import AzureInfra
from core.infra.database import DatabaseSessionManager
from core.infra.database.tables import (
    Conversation,
    Turn,
    TurnStatus,
    TurnStopReason,
)
from core.infra.errors import SandboxStartError
from core.infra.sandboxes import SandboxRef, build_egress_policy
from core.workspaces import ensure_workspace_storage

from .actions import set_turn_launched, stop_turn
from .errors import TurnLaunchError, TurnNotActiveError
from .live import announce_turn_stopped
from .prewarm import prewarm_create_in_flight

logger = logging.getLogger(__name__)

# Label naming the turn a sandbox runs, next to the workspace's own labels.
TURN_LABEL = "turn"
# Where the runner and its files live in the sandbox image (apps/sandbox/Dockerfile).
AGENT_USER = "agent"
AGENT_HOME = "/home/agent"
TURNS_DIR = f"{AGENT_HOME}/turns"
RUNNER = "/opt/venv/bin/runner"
# Runs the runner in the cgroup that caps the agent's commands (see the script).
AGENT_CGROUP = "/usr/local/sbin/agent-cgroup"
# Sandbox states a launch never adopts (as in AzureSandboxes.find_sandbox).
DEAD_STATES = frozenset({"failed", "deleting"})
# How often a launch looks again while a prewarm's create is in flight.
PREWARM_POLL_S = 0.5


@dataclass(frozen=True)
class TurnLaunchConfig:
    """How the API runs turns.

    Attributes:
        api_base_url: Base URL the runner calls the ``/internal`` routes on: the
            API's public URL. Its host is the egress policy's only allowed
            destination besides Anthropic.
        max_turns: Most agent loop iterations per turn.
        timeout_s: Wall-clock limit of a turn, in seconds. Keep it well below the
            sandbox group's ``defaultTimeoutSeconds``.
        model: Claude model id.
        sandbox_lifetime_s: How long a sandbox lives from its creation before
            Azure deletes it: the sandbox group's ``defaultTimeoutSeconds``. A
            prewarmed sandbox is only used while that leaves time for a turn.
    """

    api_base_url: str
    max_turns: int
    timeout_s: int
    model: str = DEFAULT_MODEL
    sandbox_lifetime_s: int = 3600


async def launch_turn(
    db: DatabaseSessionManager,
    infra: AzureInfra,
    redis: Redis,
    *,
    turn_id: uuid.UUID,
    config: TurnLaunchConfig,
) -> Turn | None:
    """Start a ``starting`` turn in a new sandbox of its own.

    1. Makes sure the workspace's container and volume exist, and waits while a
       prewarm's create is in flight (``prewarm_create_in_flight``), so the next
       step sees its sandbox.
    2. Adopts the workspace's sandbox labelled with this turn, if there is one
       and it comes up Running: a prewarm the turn adopted (``take_prewarm``), or
       one an earlier attempt at this launch created. Deletes every other
       sandbox labelled with the workspace and waits until it is gone: two
       sandboxes mounting one blob volume could corrupt files.
    3. Otherwise creates the sandbox: the workspace volume at ``/workspace``, the
       turn egress policy, labels ``{workspace, turn}`` (``turn_sandbox_args``).
    4. Issues the runner's token (``set_turn_launched``). The turn stays
       ``starting``: the runner checks in before the agent does anything, and
       only that makes the turn ``running`` (``set_turn_running``).
    5. Writes ``turn.json`` to the sandbox's local disk (not the volume) and starts
       the runner detached, as the ``agent`` user.

    Any failure fails the turn (``error``; no agent has run) and publishes that;
    the recovery loop then deletes its sandbox. The reason goes to the log only. If
    the turn was stopped meanwhile, the sandbox just created is deleted here, since
    the recovery loop may have finished the turn before it existed. Opens its own
    sessions, since it commits between Azure calls. The recovery loop runs it on
    a turn it has claimed (``launch_due_turn``). Safe to repeat after a launch cut
    off midway: step 2 adopts that launch's sandbox, in which no runner was
    started yet, and ``set_turn_launched`` only takes a turn that is still
    ``starting``.

    Args:
        db: Database to open sessions on.
        infra: Azure clients.
        redis: Redis client for the turn's live events.
        turn_id: Id of the turn, as ``start_turn`` created it.
        config: How turns are run.

    Returns:
        The launched turn, still ``starting``, or None if it wasn't launched: it
        wasn't ``starting`` any more, or the launch failed.
    """
    async with db.session() as session:
        turn = await session.get(Turn, turn_id)
        if turn is None or turn.status != TurnStatus.STARTING:
            logger.warning("Turn %s isn't starting; not launching it", turn_id)
            return None
        conversation = await session.get(Conversation, turn.conversation_id)
        assert conversation is not None
        prompt, session_id = turn.prompt, conversation.session_id
        conversation_id = conversation.id
        try:
            workspace = await ensure_workspace_storage(
                session, infra, workspace_id=conversation.workspace_id
            )
        except Exception:
            logger.exception("Couldn't prepare the workspace of turn %s", turn_id)
            if stopped := await stop_turn(
                session, turn_id=turn_id, stop_reason=TurnStopReason.ERROR
            ):
                await announce_turn_stopped(redis, stopped)
            return None
        volume, workspace_labels = workspace.storage_name, workspace.sandbox_labels

    logger.info("Launching turn %s", turn_id)
    sandbox_id: str | None = None
    try:
        await _wait_for_prewarm_create(db, conversation_id=conversation_id)
        ref = await _adopt_sandbox(
            infra, turn_id=turn_id, volume=volume, workspace_labels=workspace_labels
        )
        if ref is None:
            ref = await infra.sandboxes.create_sandbox(
                **turn_sandbox_args(
                    volume=volume,
                    workspace_labels=workspace_labels,
                    turn_id=turn_id,
                    config=config,
                )
            )
        sandbox_id = ref.id
        async with db.session() as session:
            turn, token = await set_turn_launched(
                session, turn_id=turn_id, sandbox_id=ref.id
            )
        spec = TurnSpec(
            turn_id=turn_id,
            conversation_id=turn.conversation_id,
            prompt=prompt,
            session_id=uuid.UUID(session_id) if session_id else None,
            api_base_url=config.api_base_url,  # pyright: ignore[reportArgumentType]
            token=SecretStr(token),
            model=config.model,
            max_turns=config.max_turns,
            timeout_s=config.timeout_s,
        )
        spec_path = f"{TURNS_DIR}/{turn_id}.json"
        # Root owns the file; the start command hands it to agent, but a sandbox
        # whose exec isn't root can't, so others may read it. AGENT_HOME (0700)
        # keeps other users out.
        await infra.sandboxes.write_file(
            ref.id, spec_path, spec.model_dump_json(), mode=0o644
        )
        result = await infra.sandboxes.exec(ref.id, _start_command(turn_id, spec_path))
        if result.exit_code != 0:
            raise TurnLaunchError(
                f"Runner didn't start (exit {result.exit_code}): "
                f"{(result.stderr or result.stdout)[-500:]}"
            )
    except TurnNotActiveError:
        logger.warning("Turn %s was stopped while it was launched", turn_id)
        await release_turn_sandbox(infra, turn_id=turn_id, sandbox_id=sandbox_id)
        return None
    except Exception:
        logger.exception("Couldn't launch turn %s", turn_id)
        async with db.session() as session:
            stopped = await stop_turn(
                session, turn_id=turn_id, stop_reason=TurnStopReason.ERROR
            )
            # stop_turn loaded the turn before committing: reading it does no IO.
            if stopped:
                await announce_turn_stopped(redis, stopped)
        return None
    logger.info(
        "Turn %s runs in sandbox %s (runner pid %s)",
        turn_id,
        ref.id,
        result.stdout.strip(),
    )
    return turn


async def release_turn_sandbox(
    infra: AzureInfra, *, turn_id: uuid.UUID, sandbox_id: str | None
) -> None:
    """Delete a turn's sandbox and wait until it is gone.

    Only for a launch whose turn was stopped while it ran; the recovery loop
    deletes every other turn's sandbox. Never raises: a sandbox left behind costs
    cores until the sandbox group's timeout deletes it, so the error is logged.

    Args:
        infra: Azure clients.
        turn_id: Id of the turn.
        sandbox_id: The turn's sandbox, if known. If None, sandboxes labelled with
            the turn are deleted instead (a launch that failed before recording it).
    """
    try:
        if sandbox_id is not None:
            ids = [sandbox_id]
        else:
            refs = await infra.sandboxes.list_sandboxes(
                labels={TURN_LABEL: turn_id.hex}
            )
            ids = [ref.id for ref in refs]
        for sandbox in ids:
            await infra.sandboxes.delete_sandbox(sandbox)
            logger.info("Deleted sandbox %s of turn %s", sandbox, turn_id)
    except Exception:
        logger.exception("Couldn't delete the sandbox of turn %s", turn_id)


class TurnSandboxArgs(TypedDict):
    """Arguments of ``create_sandbox`` and ``begin_create_sandbox`` for a turn."""

    volume_name: str
    labels: dict[str, str]
    egress_policy: EgressPolicy


def turn_sandbox_args(
    *,
    volume: str,
    workspace_labels: Mapping[str, str],
    turn_id: uuid.UUID,
    config: TurnLaunchConfig,
) -> TurnSandboxArgs:
    """Describe the sandbox a turn runs in, for creating it.

    The launch creates it this way, and so does a prewarm, ahead of the turn
    whose id it reserved: the workspace volume, labels ``{workspace, turn}``, and
    the turn egress policy.

    Args:
        volume: The workspace's volume (``Workspace.storage_name``).
        workspace_labels: The workspace's labels (``Workspace.sandbox_labels``).
        turn_id: Id of the turn the sandbox is for.
        config: How turns are run.

    Returns:
        Keyword arguments for ``create_sandbox`` or ``begin_create_sandbox``.

    Raises:
        ValueError: If ``config.api_base_url`` has no host.
    """
    return TurnSandboxArgs(
        volume_name=volume,
        labels={**workspace_labels, TURN_LABEL: turn_id.hex},
        egress_policy=build_egress_policy(_host(config.api_base_url)),
    )


async def _wait_for_prewarm_create(
    db: DatabaseSessionManager, *, conversation_id: uuid.UUID
) -> None:
    # Bounded by the create's claim, which prewarm_create_in_flight checks.
    while True:
        async with db.session() as session:
            if not await prewarm_create_in_flight(
                session, conversation_id=conversation_id
            ):
                return
        await asyncio.sleep(PREWARM_POLL_S)


async def _adopt_sandbox(
    infra: AzureInfra,
    *,
    turn_id: uuid.UUID,
    volume: str,
    workspace_labels: Mapping[str, str],
) -> SandboxRef | None:
    """Bring the turn's own sandbox to Running and delete every other one.

    Returns the Running sandbox, or None if there is none or it won't start (it
    is deleted then too), for the caller to create one.
    """
    refs = await infra.sandboxes.list_sandboxes(labels=workspace_labels)
    own = next(
        (
            ref
            for ref in refs
            if ref.labels.get(TURN_LABEL) == turn_id.hex
            and ref.state.lower() not in DEAD_STATES
        ),
        None,
    )
    for ref in refs:
        if ref is not own:
            logger.warning("Deleting leftover sandbox %s of %s", ref.id, volume)
            await infra.sandboxes.delete_sandbox(ref.id)
    if own is None:
        return None
    try:
        running = await infra.sandboxes.ensure_running(own.id)
    except SandboxStartError:
        logger.warning("Sandbox %s of turn %s didn't start", own.id, turn_id)
        await infra.sandboxes.delete_sandbox(own.id)
        return None
    logger.info("Turn %s adopts its prewarmed sandbox %s", turn_id, own.id)
    return running


def _host(url: str) -> str:
    host = urlsplit(url).hostname
    if not host:
        raise ValueError(f"No host in the API base URL {url!r}")
    return host


def _start_command(turn_id: uuid.UUID, spec_path: str) -> str:
    """Shell command that starts the runner detached and prints its pid.

    ``exec`` runs as root in our image: the runner starts in the agent's cgroup
    (``AGENT_CGROUP``), as ``agent`` (Claude Code refuses ``bypassPermissions``
    as root), and the spec must be readable by it. An image whose exec isn't
    root starts the runner as is, uncapped. HOME is set explicitly, so nothing
    depends on how the exec shell sets it up.
    """
    spec = shlex.quote(spec_path)
    log = shlex.quote(f"{TURNS_DIR}/{turn_id}.log")
    pid = shlex.quote(f"{TURNS_DIR}/{turn_id}.pid")
    return (
        "set -e; as=; "
        f'if [ "$(id -u)" = 0 ]; then chown {AGENT_USER}:{AGENT_USER} {spec}; '
        f'as="{AGENT_CGROUP} runuser -u {AGENT_USER} --"; fi; '
        f"cd {AGENT_HOME}; "
        f"$as env HOME={AGENT_HOME} setsid nohup {RUNNER} {spec} "
        f"> {log} 2>&1 < /dev/null & echo $! > {pid}; cat {pid}"
    )

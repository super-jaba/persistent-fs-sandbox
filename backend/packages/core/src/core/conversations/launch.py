import logging
import shlex
import uuid
from dataclasses import dataclass
from urllib.parse import urlsplit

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
from core.infra.sandboxes import build_egress_policy
from core.workspaces import ensure_workspace_storage

from .actions import set_turn_launched, stop_turn
from .errors import TurnLaunchError, TurnNotActiveError
from .live import announce_turn_stopped

logger = logging.getLogger(__name__)

# Label naming the turn a sandbox runs, next to the workspace's own labels.
TURN_LABEL = "turn"
# Where the runner and its files live in the sandbox image (apps/sandbox/Dockerfile).
AGENT_USER = "agent"
AGENT_HOME = "/home/agent"
TURNS_DIR = f"{AGENT_HOME}/turns"
RUNNER = "/opt/venv/bin/runner"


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
    """

    api_base_url: str
    max_turns: int
    timeout_s: int
    model: str = DEFAULT_MODEL


async def launch_turn(
    db: DatabaseSessionManager,
    infra: AzureInfra,
    redis: Redis,
    *,
    turn_id: uuid.UUID,
    config: TurnLaunchConfig,
) -> Turn | None:
    """Start a ``starting`` turn in a new sandbox of its own.

    1. Makes sure the workspace's container and volume exist.
    2. Deletes any sandbox still labelled with the workspace and waits until it
       is gone: two sandboxes mounting one blob volume could corrupt files.
    3. Creates the sandbox: the workspace volume at ``/workspace``, the turn
       egress policy, labels ``{workspace, turn}``.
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
    off midway: step 2 removes that launch's sandbox, and ``set_turn_launched``
    only takes a turn that is still ``starting``.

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
        for ref in await infra.sandboxes.list_sandboxes(labels=workspace_labels):
            logger.warning("Deleting leftover sandbox %s of %s", ref.id, volume)
            await infra.sandboxes.delete_sandbox(ref.id)
        ref = await infra.sandboxes.create_sandbox(
            volume_name=volume,
            labels={**workspace_labels, TURN_LABEL: turn_id.hex},
            egress_policy=build_egress_policy(_host(config.api_base_url)),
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
        # Root owns the file, and exec runs as agent in our image, so the runner
        # needs read access for others; AGENT_HOME (0700) keeps other users out.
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


def _host(url: str) -> str:
    host = urlsplit(url).hostname
    if not host:
        raise ValueError(f"No host in the API base URL {url!r}")
    return host


def _start_command(turn_id: uuid.UUID, spec_path: str) -> str:
    """Shell command that starts the runner detached and prints its pid.

    ``exec`` may run as root: the runner must run as ``agent`` (Claude Code
    refuses ``bypassPermissions`` as root), and the spec must be readable by it.
    HOME is set explicitly, so nothing depends on how the exec shell sets it up.
    """
    spec = shlex.quote(spec_path)
    log = shlex.quote(f"{TURNS_DIR}/{turn_id}.log")
    pid = shlex.quote(f"{TURNS_DIR}/{turn_id}.pid")
    return (
        "set -e; as=; "
        f'if [ "$(id -u)" = 0 ]; then chown {AGENT_USER}:{AGENT_USER} {spec}; '
        f'as="runuser -u {AGENT_USER} --"; fi; '
        f"cd {AGENT_HOME}; "
        f"$as env HOME={AGENT_HOME} setsid nohup {RUNNER} {spec} "
        f"> {log} 2>&1 < /dev/null & echo $! > {pid}; cat {pid}"
    )

"""Runs one turn: resume, run the agent, save, report."""

import asyncio
import logging
import uuid
from contextlib import suppress
from enum import IntEnum
from typing import cast

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKClient,
    HookMatcher,
    Message,
    ResultMessage,
    ToolUseBlock,
)
from claude_agent_sdk.types import HookEvent, SessionStore

from agent_protocol import StopReason, TurnOutcome, TurnResult, TurnSpec

from .client import ApiClient
from .errors import Superseded
from .events import LiveEvents
from .hooks import build_hooks
from .prompt import SYSTEM_PROMPT_APPEND
from .settings import Settings
from .shipper import TranscriptShipper
from .state import TurnState
from .store import LoadOnlyStore

logger = logging.getLogger(__name__)
cli_logger = logging.getLogger("sandbox.cli")

# Subagents write separate transcripts the hooks don't ship; WebFetch is blocked by
# egress anyway; WebSearch runs on Anthropic's side and would bypass egress.
DISALLOWED_TOOLS = ["Task", "Agent", "WebSearch", "WebFetch"]
# Hitting max_turns ends the turn normally: the user can carry on from it.
MAX_TURNS_SUBTYPE = "error_max_turns"

# After a failed save tells the CLI to stop, how long it gets to end the turn itself
# before it is interrupted.
_STOP_GRACE_S = 15.0
_INTERRUPT_TIMEOUT_S = 10.0
# How long the final flush waits for the last assistant message to be written.
_FINAL_WAIT_S = 5.0
# CLI environment on top of the image's. Fine-grained tool streaming makes the API
# stream a tool's input as the model writes it; otherwise a long Write or Bash
# input can arrive in one piece once complete, and the UI can't show it growing.
_CLI_ENV = {
    "ENABLE_CLAUDEAI_MCP_SERVERS": "false",
    "CLAUDE_CODE_ENABLE_FINE_GRAINED_TOOL_STREAMING": "1",
}


class ExitCode(IntEnum):
    """The runner's exit status."""

    COMPLETED = 0  # completed and reported
    FAILED = 1  # failed and reported
    SUPERSEDED = 2  # the turn was no longer running; nothing reported
    UNREPORTED = 3  # couldn't report how the turn ended


async def run_turn(spec: TurnSpec, settings: Settings) -> ExitCode:
    """Run one turn of a conversation and report how it ended.

    Checks in with the API first and starts nothing unless it may: a turn stopped
    before its runner checked in is already over, and its workspace must not be
    touched. Then resumes the conversation's session from the API (unless this is
    its first turn), runs the agent on the prompt under ``spec.timeout_s``, saves the
    transcript at every save point and streams live events meanwhile, then reports
    the result to the API before closing the SDK client (closing deletes the
    resumed transcript). Sends a heartbeat every ``HEARTBEAT_INTERVAL_S``
    throughout; a 409 on one stops the turn like a 409 on a save.

    Args:
        spec: The turn, as read from ``turn.json``.
        settings: Runner settings.

    Returns:
        How the runner should exit.
    """
    loop = asyncio.get_running_loop()
    deadline = loop.time() + spec.timeout_s
    logger.info(
        "Starting turn %s (%s)",
        spec.turn_id,
        f"resuming session {spec.session_id}" if spec.session_id else "new session",
    )
    async with ApiClient(
        base_url=str(spec.api_base_url),
        turn_id=spec.turn_id,
        token=spec.token.get_secret_value(),
        retry_s=settings.SAVE_RETRY_S,
        request_timeout_s=settings.REQUEST_TIMEOUT_S,
        sandbox_auth=(
            settings.SANDBOX_AUTH.get_secret_value() if settings.SANDBOX_AUTH else None
        ),
    ) as api:
        try:
            await api.start()
        except Superseded:
            logger.warning("Turn %s was stopped before it started", spec.turn_id)
            return ExitCode.SUPERSEDED
        except Exception:
            # The API fails the turn when the check-in doesn't arrive in time.
            logger.exception("Couldn't check in")
            return ExitCode.UNREPORTED
        state = TurnState()
        shipper = TranscriptShipper(api)
        store = LoadOnlyStore(api) if spec.session_id is not None else None
        hooks = build_hooks(
            shipper,
            state,
            timeout_s=settings.HOOK_TIMEOUT_S,
            max_image_pixels=settings.READ_IMAGE_MAX_MEGAPIXELS * 1_000_000,
        )
        sdk = ClaudeSDKClient(_options(spec, settings, store, hooks))
        # From the check-in, before the agent starts (loading the history can
        # take a while), until the result is reported.
        heartbeats = asyncio.create_task(
            _heartbeat_loop(api, state, settings.HEARTBEAT_INTERVAL_S),
            name="heartbeat",
        )
        try:
            return await _run(
                spec, deadline, api, state, shipper, store, sdk, heartbeats
            )
        finally:
            heartbeats.cancel()
            with suppress(asyncio.CancelledError):
                await heartbeats


async def _run(
    spec: TurnSpec,
    deadline: float,
    api: ApiClient,
    state: TurnState,
    shipper: TranscriptShipper,
    store: LoadOnlyStore | None,
    sdk: ClaudeSDKClient,
    heartbeats: asyncio.Task[None],
) -> ExitCode:
    """Connect the agent, run it, save what is left and report the result.

    The heartbeats stop just before the report: once the turn has ended, the API
    answers them with 409.
    """
    try:
        async with asyncio.timeout_at(deadline):
            await sdk.connect()
    except Exception as exc:
        logger.exception("The agent failed to start")
        if _caused_by(exc, Superseded):
            return ExitCode.SUPERSEDED
        if isinstance(exc, TimeoutError):
            reason = StopReason.TIMEOUT
        elif store is not None:
            reason = StopReason.HISTORY_UNAVAILABLE
        else:
            reason = StopReason.ERROR
        heartbeats.cancel()
        return await _report(
            api,
            TurnResult(
                status=TurnOutcome.FAILED,
                session_id=spec.session_id,
                stop_reason=reason,
            ),
        )

    if state.superseded:
        # A heartbeat got 409 while the history loaded: don't start the agent.
        logger.warning("Turn %s is no longer running; stopping", spec.turn_id)
        await sdk.disconnect()
        return ExitCode.SUPERSEDED

    events = LiveEvents(api)
    events.start()
    try:
        if store is not None:
            shipper.skip_lines = store.loaded
        result = await _run_agent(sdk, spec, state, deadline, events)
        if shipper.last_path is not None and _should_final_flush(state):
            # Anything written after the last save point: after Stop, or up
            # to where a timed-out turn was interrupted.
            await _final_flush(shipper, state)
        # The last deltas reach the UI before the API ends the stream.
        await events.aclose()
        if state.superseded:
            logger.warning("Turn %s is no longer running; stopping", spec.turn_id)
            return ExitCode.SUPERSEDED
        heartbeats.cancel()
        return await _report(api, _result(spec, state, shipper, result))
    finally:
        await events.aclose()
        await sdk.disconnect()


async def _heartbeat_loop(api: ApiClient, state: TurnState, interval_s: float) -> None:
    """Send a heartbeat every ``interval_s`` until cancelled or superseded.

    A 409 means the turn is being stopped: it is recorded, so the main loop
    interrupts the agent, and the heartbeats stop.
    """
    while True:
        try:
            await api.heartbeat()
        except Superseded as exc:
            logger.warning("The API is stopping the turn")
            state.record(exc)
            return
        await asyncio.sleep(interval_s)


def _options(
    spec: TurnSpec,
    settings: Settings,
    store: LoadOnlyStore | None,
    hooks: dict[HookEvent, list[HookMatcher]],
) -> ClaudeAgentOptions:
    return ClaudeAgentOptions(
        cwd=settings.WORKSPACE_DIR,
        model=spec.model,
        max_turns=spec.max_turns,
        # The microVM is the security boundary.
        permission_mode="bypassPermissions",
        setting_sources=[],
        system_prompt={
            "type": "preset",
            "preset": "claude_code",
            "append": SYSTEM_PROMPT_APPEND,
        },
        disallowed_tools=DISALLOWED_TOOLS,
        # No MCP servers: none configured, and none from a logged-in Claude
        # account (local runs), which would hand the agent its connectors.
        strict_mcp_config=True,
        env=_cli_env(settings),
        hooks=hooks,
        # LiveEvents doesn't stream thinking, so the UI would sit silent through it,
        # often for several seconds before the first token.
        thinking={"type": "disabled"},
        # Stream events (text, tool input as it is written) for LiveEvents.
        include_partial_messages=True,
        # Only resumed turns use the store; the SDK then rebuilds the transcript
        # in a temp CLAUDE_CONFIG_DIR, so the runner must not set that itself.
        resume=str(spec.session_id) if spec.session_id is not None else None,
        # Duck-typed: the SDK probes for the protocol's optional methods.
        session_store=cast(SessionStore | None, store),
        stderr=cli_logger.info,
    )


def _cli_env(settings: Settings) -> dict[str, str]:
    # The CLI creates the cgroup next to its own (agent-cgroup makes that
    # possible); without a writable cgroup2 tree, commands run uncapped.
    limit = settings.TOOL_MEMORY_LIMIT_MB * 1024 * 1024
    return {**_CLI_ENV, "CLAUDE_CODE_TOOL_MEMORY_LIMIT": str(limit)}


async def _run_agent(
    sdk: ClaudeSDKClient,
    spec: TurnSpec,
    state: TurnState,
    deadline: float,
    events: LiveEvents,
) -> ResultMessage | None:
    """Send the prompt and read messages until the result; never raises."""
    timeout = asyncio.timeout_at(deadline)
    try:
        async with timeout:
            await sdk.query(spec.prompt)
            return await _receive(sdk, state, events)
    except TimeoutError as exc:
        if timeout.expired():
            logger.warning("Turn %s ran past %ds", spec.turn_id, spec.timeout_s)
            state.record_timeout()
        else:
            logger.exception("The agent failed")
            state.record(exc)
    except Exception as exc:
        logger.exception("The agent failed")
        state.record(exc)
    await _interrupt(sdk)
    return None


async def _receive(
    sdk: ClaudeSDKClient, state: TurnState, events: LiveEvents
) -> ResultMessage | None:
    """Read messages until the ``ResultMessage``, feeding each to ``events``.

    Records the last assistant message's uuid in ``state``, so the final flush
    can wait until it is in the transcript.

    Once a save point fails, the hook has told the CLI to stop; if it doesn't end
    the turn within ``_STOP_GRACE_S``, it is interrupted.
    """
    messages = aiter(sdk.receive_response())
    stopped = asyncio.ensure_future(state.stopped.wait())
    pending: asyncio.Future[Message | None] | None = None
    try:
        while True:
            pending = asyncio.ensure_future(anext(messages, None))
            await asyncio.wait({pending, stopped}, return_when=asyncio.FIRST_COMPLETED)
            if not pending.done():
                done, _ = await asyncio.wait({pending}, timeout=_STOP_GRACE_S)
                if not done:
                    logger.warning("The agent didn't stop after a failed save point")
                    await _interrupt(sdk)
                    return None
            message = pending.result()
            if message is None:
                return None
            events.feed(message)
            _log(message)
            if isinstance(message, AssistantMessage) and message.uuid:
                state.last_assistant = message.uuid
            if isinstance(message, ResultMessage):
                return message
    finally:
        stopped.cancel()
        if pending is not None and not pending.done():
            pending.cancel()
            with suppress(asyncio.CancelledError, Exception):
                await pending


def _should_final_flush(state: TurnState) -> bool:
    # After a failed save there is no point; after a timeout, save what ran.
    return not state.failed or state.stop_reason is StopReason.TIMEOUT


async def _final_flush(shipper: TranscriptShipper, state: TurnState) -> None:
    assert shipper.last_path is not None and shipper.session_id is not None
    try:
        await shipper.flush(
            shipper.last_path,
            shipper.session_id,
            entry=state.last_assistant,
            wait_s=_FINAL_WAIT_S,
        )
    except Exception as exc:
        logger.exception("Final save failed")
        state.record(exc)


async def _interrupt(sdk: ClaudeSDKClient) -> None:
    try:
        async with asyncio.timeout(_INTERRUPT_TIMEOUT_S):
            await sdk.interrupt()
    except Exception:
        logger.warning("Couldn't interrupt the agent", exc_info=True)


def _result(
    spec: TurnSpec,
    state: TurnState,
    shipper: TranscriptShipper,
    result: ResultMessage | None,
) -> TurnResult:
    session_id = (
        (result.session_id if result is not None else None)
        or shipper.session_id
        or spec.session_id
    )
    stop_reason = state.stop_reason
    if stop_reason is None:
        if result is None:
            logger.error("The agent ended without a result")
            stop_reason = StopReason.ERROR
        elif result.subtype != MAX_TURNS_SUBTYPE and (
            result.is_error or result.subtype != "success"
        ):
            # The CLI reports some failures (e.g. a rejected API key) as
            # subtype "success" with is_error set.
            logger.error(
                "The agent ended with %s: %s",
                result.subtype,
                (result.result or "")[:500],
            )
            stop_reason = StopReason.ERROR
    return TurnResult(
        status=TurnOutcome.FAILED if stop_reason else TurnOutcome.COMPLETED,
        session_id=uuid.UUID(str(session_id)) if session_id else None,
        stop_reason=stop_reason,
        result_subtype=result.subtype if result is not None else None,
        usage=result.usage if result is not None else None,
    )


async def _report(api: ApiClient, result: TurnResult) -> ExitCode:
    logger.info(
        "Turn %s%s",
        result.status.value,
        f" ({result.stop_reason.value})" if result.stop_reason else "",
    )
    try:
        await api.complete(result)
    except Superseded:
        logger.warning("The turn was already finished; result not reported")
        return ExitCode.SUPERSEDED
    except Exception:
        logger.exception("Couldn't report the turn's result")
        return ExitCode.UNREPORTED
    if result.status is TurnOutcome.COMPLETED:
        return ExitCode.COMPLETED
    return ExitCode.FAILED


def _log(message: Message) -> None:
    if isinstance(message, AssistantMessage):
        for block in message.content:
            if isinstance(block, ToolUseBlock):
                logger.info("Tool call %s (%s)", block.name, block.id)
    elif isinstance(message, ResultMessage):
        logger.info(
            "Result %s after %d model turns, cost $%s",
            message.subtype,
            message.num_turns,
            message.total_cost_usd,
        )


def _caused_by(exc: BaseException, error: type[BaseException]) -> bool:
    """Whether ``error`` is ``exc`` or in its chain of causes."""
    seen: BaseException | None = exc
    while seen is not None:
        if isinstance(seen, error):
            return True
        seen = seen.__cause__ or seen.__context__
    return False

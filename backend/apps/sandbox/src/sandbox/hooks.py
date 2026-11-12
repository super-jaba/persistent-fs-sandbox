"""SDK hooks: transcript save points and the background-Bash guard."""

import logging

from claude_agent_sdk import HookContext, HookInput, HookJSONOutput, HookMatcher
from claude_agent_sdk.types import HookEvent

from .shipper import TranscriptShipper
from .state import TurnState

logger = logging.getLogger(__name__)

# Tools that change something: their decision is saved before they run.
MUTATING_TOOLS = "Bash|Write|Edit|NotebookEdit"

# How long PreToolUse waits for the assistant message to reach the transcript; the
# CLI writes it about 0.1 s after the hook fires.
CALL_WAIT_S = 5.0

_STOP_REASON = "The conversation couldn't be saved, so this turn was stopped."
_BACKGROUND_DENIED = (
    "Background commands are not allowed: they are killed when your reply ends. "
    "Run the command in the foreground."
)


def build_hooks(
    shipper: TranscriptShipper, state: TurnState, *, timeout_s: float
) -> dict[HookEvent, list[HookMatcher]]:
    """Build the hooks for ``ClaudeAgentOptions.hooks``.

    Save points (each ships the transcript and waits for the API's ack):

    - ``PreToolUse`` on ``MUTATING_TOOLS``: waits until the assistant message
      with the call is in the transcript, then ships it, so the decision is
      saved before the tool runs. Everything before it (earlier tool results
      included) goes with it.
    - ``PostToolUse``, ``PostToolUseFailure`` and ``Stop``: ship what is there.
      The CLI writes a tool's result only after these hooks return, so they
      can't save their own result; they save the step before and keep the
      turn's ``last_seen_at`` fresh. The final flush after the result message
      saves the rest.

    If a save fails, the error is recorded in ``state`` and the hook tells the
    CLI to stop (and, before a tool, denies it). Every later hook does the same.
    ``PreToolUse`` on ``Bash`` also denies commands with ``run_in_background``.

    Args:
        shipper: Ships the transcript.
        state: Where failures are recorded.
        timeout_s: Timeout the CLI gives each hook. Must exceed the client's
            retry window, or a slow save would be skipped silently.

    Returns:
        Hook matchers by event.
    """

    async def save_point(
        input_data: HookInput, tool_use_id: str | None, context: HookContext
    ) -> HookJSONOutput:
        event = input_data["hook_event_name"]
        if not state.failed:
            try:
                sent = await shipper.flush(
                    input_data["transcript_path"],
                    input_data["session_id"],
                    call=tool_use_id if event == "PreToolUse" else None,
                    wait_s=CALL_WAIT_S,
                )
                logger.debug("Save point %s (%s): %d entries", event, tool_use_id, sent)
            except Exception as exc:
                logger.exception("Save point %s failed", event)
                state.record(exc)
        if state.failed:
            return _stop(event)
        return {}

    async def deny_background_bash(
        input_data: HookInput, tool_use_id: str | None, context: HookContext
    ) -> HookJSONOutput:
        tool_input = input_data.get("tool_input") or {}
        if tool_input.get("run_in_background"):
            logger.info("Denied a background Bash command")
            return {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "deny",
                    "permissionDecisionReason": _BACKGROUND_DENIED,
                }
            }
        return {}

    return {
        "PreToolUse": [
            HookMatcher(
                matcher="Bash",
                hooks=[deny_background_bash],
                timeout=timeout_s,
                on_failure="block",
            ),
            HookMatcher(
                matcher=MUTATING_TOOLS,
                hooks=[save_point],
                timeout=timeout_s,
                on_failure="block",
            ),
        ],
        "PostToolUse": [HookMatcher(hooks=[save_point], timeout=timeout_s)],
        "PostToolUseFailure": [HookMatcher(hooks=[save_point], timeout=timeout_s)],
        "Stop": [HookMatcher(hooks=[save_point], timeout=timeout_s)],
    }


def _stop(event: str) -> HookJSONOutput:
    output: HookJSONOutput = {"continue_": False, "stopReason": _STOP_REASON}
    if event == "PreToolUse":
        output["hookSpecificOutput"] = {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": _STOP_REASON,
        }
    return output

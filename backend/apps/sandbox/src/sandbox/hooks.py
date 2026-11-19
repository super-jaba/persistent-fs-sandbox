"""SDK hooks: transcript save points and the background-Bash and Read guards."""

import logging
from pathlib import Path

from claude_agent_sdk import HookContext, HookInput, HookJSONOutput, HookMatcher
from claude_agent_sdk.types import HookEvent
from PIL import Image, UnidentifiedImageError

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
_IMAGE_TOO_LARGE = (
    "This image is {megapixels:.0f} megapixels, too large to read: the limit is "
    "{limit:.0f}. Make a smaller copy with a script and read that instead."
)
# What the Read tool decodes as an image. The CLI decodes it in its own process,
# where a huge one would run the CLI out of memory rather than fail on its own.
IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".gif", ".webp"})
# Only the header is read, so Pillow's own guard against huge images isn't needed.
Image.MAX_IMAGE_PIXELS = None


def build_hooks(
    shipper: TranscriptShipper,
    state: TurnState,
    *,
    timeout_s: float,
    max_image_pixels: int,
) -> dict[HookEvent, list[HookMatcher]]:
    """Build the hooks for ``ClaudeAgentOptions.hooks``.

    Save points (each ships the transcript and waits for the API's ack):

    - ``PreToolUse`` on ``MUTATING_TOOLS``: waits until the assistant message
      with the call is in the transcript, then ships it, so the decision is
      saved before the tool runs. Everything before it (earlier tool results
      included) goes with it.
    - ``PostToolUse``, ``PostToolUseFailure`` and ``Stop``: ship what is there.
      The CLI writes a tool's result only after these hooks return, so they
      can't save their own result; they save the step before. The final flush
      after the result message saves the rest.

    If a save fails, the error is recorded in ``state`` and the hook tells the
    CLI to stop (and, before a tool, denies it). Every later hook does the same.
    ``PreToolUse`` on ``Bash`` also denies commands with ``run_in_background``,
    and on ``Read`` denies images over ``max_image_pixels``.

    Args:
        shipper: Ships the transcript.
        state: Where failures are recorded.
        timeout_s: Timeout the CLI gives each hook. Must exceed the client's
            retry window, or a slow save would be skipped silently.
        max_image_pixels: The largest image the Read tool may decode.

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

    async def deny_huge_image(
        input_data: HookInput, tool_use_id: str | None, context: HookContext
    ) -> HookJSONOutput:
        tool_input = input_data.get("tool_input") or {}
        path = Path(input_data.get("cwd") or ".") / str(tool_input.get("file_path"))
        pixels = image_pixels(path)
        if pixels is None or pixels <= max_image_pixels:
            return {}
        logger.info("Denied reading a %d-pixel image", pixels)
        reason = _IMAGE_TOO_LARGE.format(
            megapixels=pixels / 1e6, limit=max_image_pixels / 1e6
        )
        return {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": reason,
            }
        }

    return {
        "PreToolUse": [
            HookMatcher(
                matcher="Bash",
                hooks=[deny_background_bash],
                timeout=timeout_s,
                on_failure="block",
            ),
            HookMatcher(matcher="Read", hooks=[deny_huge_image], timeout=timeout_s),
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


def image_pixels(path: Path) -> int | None:
    """Return the pixel count of the image at ``path`` from its header.

    Args:
        path: The file the Read tool was asked for.

    Returns:
        Width times height, or None if it isn't an image the Read tool decodes or
        can't be read (the tool then reports that itself).
    """
    if path.suffix.lower() not in IMAGE_SUFFIXES:
        return None
    try:
        with Image.open(path) as image:
            width, height = image.size
    except OSError, UnidentifiedImageError:
        return None
    return width * height


def _stop(event: str) -> HookJSONOutput:
    output: HookJSONOutput = {"continue_": False, "stopReason": _STOP_REASON}
    if event == "PreToolUse":
        output["hookSpecificOutput"] = {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": _STOP_REASON,
        }
    return output

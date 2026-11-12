"""Live events: SDK stream messages as protocol events, sent in the background."""

import asyncio
import logging
from contextlib import suppress
from typing import Any

from claude_agent_sdk import Message, StreamEvent, ToolResultBlock, UserMessage

from agent_protocol import (
    MAX_TOOL_RESULT_CHARS,
    Event,
    EventBatch,
    Gap,
    TextDelta,
    ToolInputDelta,
    ToolResult,
    ToolStart,
)

from .client import ApiClient
from .errors import Rejected, Superseded

logger = logging.getLogger(__name__)

# How often the sender posts what has piled up.
SEND_INTERVAL_S = 0.15
# Most events per POST.
MAX_BATCH_EVENTS = 500
# Above this much unsent text, the backlog is dropped and replaced by a Gap.
MAX_BACKLOG_CHARS = 5 * 1024 * 1024
# How long close() keeps sending what is left.
CLOSE_DRAIN_S = 3.0
# After a failed POST, the sender waits this long, doubling up to the cap.
_FIRST_BACKOFF_S = 0.5
_MAX_BACKOFF_S = 5.0


class LiveEvents:
    """Streams a turn's progress to the API for the UI: best-effort only.

    ``feed`` turns each SDK message into events (text deltas, tool calls and their
    input as the model writes it, truncated tool results) and queues them; it
    never blocks and never raises. A sender task posts the queue every
    ``SEND_INTERVAL_S``. A failed POST keeps the events for the next try; a
    backlog over ``MAX_BACKLOG_CHARS`` is replaced by a ``Gap``. A 409 (the turn
    is over) or another 4xx stops the sending for good. Nothing here can fail the
    turn: the saved transcript is the durable history.

    Example::

        events = LiveEvents(api)
        events.start()
        async for message in sdk.receive_response():
            events.feed(message)
        await events.aclose()  # before reporting the result
    """

    def __init__(self, api: ApiClient) -> None:
        """Create the outbox; nothing is sent until ``start``.

        Args:
            api: Client for the API's ``/internal`` routes.
        """
        self._api = api
        self._queue: list[Event] = []
        self._chars = 0
        self._seq = 0
        # Content block index -> tool_use id, within the current model message.
        self._tool_blocks: dict[int, str] = {}
        self._wakeup = asyncio.Event()
        self._closing = False
        self._stopped = False
        self._task: asyncio.Task[None] | None = None

    def start(self) -> None:
        """Start the sender task."""
        if self._task is None:
            self._task = asyncio.create_task(self._send_loop(), name="live-events")

    def feed(self, message: Message) -> None:
        """Queue the events in one SDK message (if any); never raises.

        Args:
            message: A message from ``receive_response`` (with partial messages
                on, stream events come among them).
        """
        if self._stopped:
            return
        try:
            if isinstance(message, StreamEvent):
                self._feed_stream_event(message.event)
            elif isinstance(message, UserMessage) and isinstance(message.content, list):
                for block in message.content:
                    if isinstance(block, ToolResultBlock):
                        self._feed_tool_result(block)
        except Exception:
            logger.warning("Couldn't map a message to live events", exc_info=True)

    async def aclose(self) -> None:
        """Send what is left (for up to ``CLOSE_DRAIN_S``), then stop the sender.

        Safe to call more than once.
        """
        if self._task is None:
            return
        task, self._task = self._task, None
        self._closing = True
        self._wakeup.set()
        try:
            await asyncio.wait_for(asyncio.shield(task), CLOSE_DRAIN_S)
        except TimeoutError:
            logger.warning("Dropped %d live events at the end", len(self._queue))
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    def _feed_stream_event(self, event: dict[str, Any]) -> None:
        kind = event.get("type")
        if kind == "message_start":
            self._tool_blocks.clear()
        elif kind == "content_block_start":
            block = event.get("content_block") or {}
            if block.get("type") == "tool_use":
                self._tool_blocks[event["index"]] = block["id"]
                self._push(
                    ToolStart(
                        seq=self._next(), tool_use_id=block["id"], name=block["name"]
                    )
                )
        elif kind == "content_block_delta":
            delta = event.get("delta") or {}
            if delta.get("type") == "text_delta" and delta.get("text"):
                self._push(TextDelta(seq=self._next(), text=delta["text"]))
            elif delta.get("type") == "input_json_delta" and delta.get("partial_json"):
                tool_use_id = self._tool_blocks.get(event.get("index", -1))
                if tool_use_id is not None:
                    self._push(
                        ToolInputDelta(
                            seq=self._next(),
                            tool_use_id=tool_use_id,
                            partial_json=delta["partial_json"],
                        )
                    )

    def _feed_tool_result(self, block: ToolResultBlock) -> None:
        content = _result_text(block.content)
        truncated = len(content) > MAX_TOOL_RESULT_CHARS
        self._push(
            ToolResult(
                seq=self._next(),
                tool_use_id=block.tool_use_id,
                content=content[:MAX_TOOL_RESULT_CHARS],
                is_error=bool(block.is_error),
                truncated=truncated,
            )
        )

    def _next(self) -> int:
        seq = self._seq
        self._seq += 1
        return seq

    def _push(self, event: Event) -> None:
        self._queue.append(event)
        self._chars += _size(event)
        if self._chars > MAX_BACKLOG_CHARS:
            dropped = len(self._queue)
            logger.warning("Live events backlog too large; dropping %d", dropped)
            self._queue = [Gap(seq=self._next(), dropped=dropped)]
            self._chars = 0
        if len(self._queue) >= MAX_BATCH_EVENTS:
            self._wakeup.set()

    async def _send_loop(self) -> None:
        backoff = _FIRST_BACKOFF_S
        while not self._stopped:
            if not self._closing:
                with suppress(TimeoutError):
                    await asyncio.wait_for(self._wakeup.wait(), SEND_INTERVAL_S)
                self._wakeup.clear()
            if not self._queue:
                if self._closing:
                    return
                continue
            batch = self._queue[:MAX_BATCH_EVENTS]
            try:
                await self._api.post_events(EventBatch(events=batch))
            except (Superseded, Rejected) as exc:
                logger.warning("Stopped sending live events: %s", exc)
                self._stopped = True
                self._queue.clear()
                return
            except Exception as exc:
                logger.debug("Couldn't send live events: %r", exc)
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, _MAX_BACKOFF_S)
                continue
            backoff = _FIRST_BACKOFF_S
            del self._queue[: len(batch)]
            self._chars = sum(_size(event) for event in self._queue)


def _result_text(content: str | list[dict[str, Any]] | None) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    parts = []
    for item in content:
        if item.get("type") == "text":
            parts.append(str(item.get("text", "")))
        else:
            parts.append(f"[{item.get('type', 'content')}]")
    return "\n".join(parts)


def _size(event: Event) -> int:
    match event:
        case TextDelta():
            return len(event.text)
        case ToolInputDelta():
            return len(event.partial_json)
        case ToolResult():
            return len(event.content)
    return 64

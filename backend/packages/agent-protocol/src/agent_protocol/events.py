"""Live events of a running turn: runner → API → Redis → browser (SSE).

Best-effort only: the saved transcript is the durable history, and the UI swaps it
in once the turn ends. The API forwards events unchanged, so these models are also
the SSE payload.
"""

from typing import Annotated, Literal

from pydantic import Field, NonNegativeInt

from ._base import ProtocolModel


class _Event(ProtocolModel):
    """Fields every event has.

    Attributes:
        seq: Number the runner gives the event, strictly increasing within a turn,
            so a resent event can be recognised and dropped.
    """

    seq: NonNegativeInt


class TextDelta(_Event):
    """A piece of assistant text, as the model generates it.

    Attributes:
        text: The new text.
    """

    type: Literal["text_delta"] = "text_delta"
    text: str


class ToolStart(_Event):
    """The model started a tool call; its input follows as ``ToolInputDelta``.

    Attributes:
        tool_use_id: Id of the tool call.
        name: Tool name, e.g. ``"Bash"``.
    """

    type: Literal["tool_start"] = "tool_start"
    tool_use_id: str
    name: str


class ToolInputDelta(_Event):
    """A piece of a tool call's input, as the model writes it.

    Attributes:
        tool_use_id: Id of the tool call.
        partial_json: The next fragment of the input's JSON; fragments joined in
            order give the whole input.
    """

    type: Literal["tool_input_delta"] = "tool_input_delta"
    tool_use_id: str
    partial_json: str


class ToolResult(_Event):
    """A tool call's result, possibly shortened; the full one is in the transcript.

    Attributes:
        tool_use_id: Id of the tool call.
        content: The result as text.
        is_error: True if the tool reported an error.
        truncated: True if ``content`` was shortened.
    """

    type: Literal["tool_result"] = "tool_result"
    tool_use_id: str
    content: str
    is_error: bool = False
    truncated: bool = False


class TurnStatusEvent(_Event):
    """The turn's status changed. ``completed`` and ``failed`` end the stream.

    Sent by the runner, and by the API when the runner can't (e.g. it died).

    Attributes:
        status: The new status.
    """

    type: Literal["turn_status"] = "turn_status"
    status: Literal["running", "completed", "failed"]


class Gap(_Event):
    """Events were dropped here; the UI should rely on the saved history.

    Attributes:
        dropped: How many events were dropped.
    """

    type: Literal["gap"] = "gap"
    dropped: NonNegativeInt


Event = Annotated[
    TextDelta | ToolStart | ToolInputDelta | ToolResult | TurnStatusEvent | Gap,
    Field(discriminator="type"),
]


class EventBatch(ProtocolModel):
    """Body of ``POST /internal/turns/{turn_id}/events``.

    Attributes:
        events: Events in ``seq`` order.

    Example::

        # Runner
        batch = EventBatch(events=[TextDelta(seq=7, text="Reading the PDF")])
        await client.post(TURN_EVENTS.format(turn_id=spec.turn_id),
                          content=batch.model_dump_json())

        # API
        @router.post(TURN_EVENTS, include_in_schema=False)
        async def post_events(turn_id: uuid.UUID, batch: EventBatch) -> None:
            await publish_events(redis, turn_id, batch.events)
    """

    events: list[Event] = Field(min_length=1)

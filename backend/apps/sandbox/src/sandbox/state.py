"""State of a running turn, shared by the hooks and the main loop."""

import asyncio
from dataclasses import dataclass, field

from agent_protocol import StopReason

from .errors import ApiUnavailable, Superseded


@dataclass
class TurnState:
    """How far a turn got, and its first failure (later ones are ignored).

    Attributes:
        stop_reason: Why the turn failed, or None while it hasn't.
        superseded: The API said the turn is no longer running; don't report.
        stopped: Set on the first failure, so the main loop stops reading.
        last_assistant: Uuid of the last assistant message the SDK yielded.
    """

    stop_reason: StopReason | None = None
    superseded: bool = False
    last_assistant: str | None = None
    stopped: asyncio.Event = field(default_factory=asyncio.Event)

    @property
    def failed(self) -> bool:
        """Whether the turn has failed or been superseded."""
        return self.superseded or self.stop_reason is not None

    def record(self, error: BaseException) -> None:
        """Record an error that ends the turn, unless one is already recorded.

        Args:
            error: ``Superseded`` marks the turn superseded; ``ApiUnavailable``
                fails it as ``log_unavailable``; anything else as ``error``.
        """
        if isinstance(error, Superseded):
            self._stop(superseded=True)
        elif isinstance(error, ApiUnavailable):
            self._stop(reason=StopReason.LOG_UNAVAILABLE)
        else:
            self._stop(reason=StopReason.ERROR)

    def record_timeout(self) -> None:
        """Fail the turn as ``timeout``, unless a failure is already recorded."""
        self._stop(reason=StopReason.TIMEOUT)

    def _stop(
        self, *, reason: StopReason | None = None, superseded: bool = False
    ) -> None:
        if self.failed:
            return
        self.stop_reason = reason
        self.superseded = superseded
        self.stopped.set()

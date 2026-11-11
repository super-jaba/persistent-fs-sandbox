"""Errors that end a turn early."""


class RunnerError(Exception):
    """Base for the runner's own errors."""


class Superseded(RunnerError):
    """The API answered 409: the turn is no longer running.

    This sandbox is a leftover; the runner stops at once without reporting.
    """


class Rejected(RunnerError):
    """The API refused a request with a 4xx other than 409 (a bug, not a retry).

    Attributes:
        status_code: The HTTP status the API returned.
    """

    def __init__(self, message: str, *, status_code: int) -> None:
        super().__init__(message)
        self.status_code = status_code


class ApiUnavailable(RunnerError):
    """The API kept failing (5xx, 429, timeouts, network) until the retry window
    ran out."""


class HistoryUnavailable(RunnerError):
    """The API returned no entries for a session that should have them.

    Resuming from nothing would silently start a fresh session, so the turn fails.
    """


class TranscriptError(RunnerError):
    """The CLI's transcript file has a line that isn't a JSON object."""

"""Session store that only loads: resume reads history from the API."""

import logging

from claude_agent_sdk.types import SessionKey, SessionStoreEntry

from .client import ApiClient
from .errors import HistoryUnavailable

logger = logging.getLogger(__name__)


class LoadOnlyStore:
    """``SessionStore`` adapter that loads a session's entries from the API.

    On resume, the SDK calls ``load()`` before starting the CLI and writes the
    entries, one per line, to a temporary transcript file the CLI resumes from.
    ``append()`` does nothing: the save-point hooks ship the transcript instead,
    because the SDK's mirror batches don't line up with them. The protocol's
    optional methods are left out; the SDK probes for them at runtime.

    Attributes:
        loaded: How many entries the last ``load()`` returned. The rebuilt
            transcript starts with exactly these lines, so the shipper skips them.

    Example::

        store = LoadOnlyStore(api)
        options = ClaudeAgentOptions(resume=str(spec.session_id), session_store=store)
        await ClaudeSDKClient(options).connect()
        shipper.skip_lines = store.loaded
    """

    def __init__(self, api: ApiClient) -> None:
        """Create the store.

        Args:
            api: Client for the API's ``/internal`` routes.
        """
        self._api = api
        self.loaded = 0

    async def load(self, key: SessionKey) -> list[SessionStoreEntry] | None:
        """Fetch every saved entry of the session in ``key``.

        Args:
            key: The SDK's session key; only ``session_id`` is used. The project
                key is derived from ``cwd``, which is the same for every turn.

        Returns:
            The entries in ``seq`` order.

        Raises:
            HistoryUnavailable: The API has no entries for the session. Returning
                none would make the SDK quietly start a fresh session.
            Superseded, Rejected, ApiUnavailable: As raised by
                ``ApiClient.load_entries``.
        """
        entries = await self._api.load_entries(key["session_id"])
        if not entries:
            raise HistoryUnavailable(
                f"No saved entries for session {key['session_id']}"
            )
        self.loaded = len(entries)
        logger.info("Loaded %d saved entries", self.loaded)
        return entries  # pyright: ignore[reportReturnType]

    async def append(self, key: SessionKey, entries: list[SessionStoreEntry]) -> None:
        """Do nothing; the save-point hooks ship the transcript.

        Args:
            key: Unused.
            entries: Unused.
        """
        del key, entries

    def __repr__(self) -> str:
        return f"LoadOnlyStore(loaded={self.loaded})"

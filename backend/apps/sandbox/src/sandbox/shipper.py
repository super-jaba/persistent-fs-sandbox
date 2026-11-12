"""Ships new lines of the CLI's transcript file to the API at each save point."""

import asyncio
import json
import logging
import uuid
from pathlib import Path
from typing import Any

from agent_protocol import MAX_ENTRY_BATCH_BYTES, EntryBatch

from .client import ApiClient
from .errors import TranscriptError

logger = logging.getLogger(__name__)

# How often a waiting flush rereads the transcript.
_POLL_S = 0.02


class TranscriptShipper:
    """Sends the transcript lines the API hasn't acknowledged yet.

    Keeps a byte offset per transcript file and advances it only after the API
    acknowledges a batch, so a failed save is resent on the next flush (the API
    dedupes). Only complete lines (ending in a newline) are sent; a line the CLI
    is still writing waits for the next flush. Flushes are serialised, since hooks
    of parallel tool calls can fire at the same time.

    Attributes:
        skip_lines: Lines at the start of the first transcript file that are
            already saved: on a resumed turn, the history the SDK rebuilt the
            file from. Set it before the first flush.
        last_path: Transcript file of the most recent flush, for the final flush.
        session_id: Claude session id of the most recent flush.

    Example::

        shipper = TranscriptShipper(api)
        shipper.skip_lines = store.loaded  # on a resumed turn

        async def save_point(input_data, tool_use_id, context):
            await shipper.flush(input_data["transcript_path"], input_data["session_id"])
            return {}
    """

    def __init__(self, api: ApiClient) -> None:
        """Create a shipper with nothing shipped yet.

        Args:
            api: Client for the API's ``/internal`` routes.
        """
        self._api = api
        self._offsets: dict[Path, int] = {}
        self._lock = asyncio.Lock()
        # tool_use ids and entry uuids already shipped, so a wait for one of them
        # ends at once.
        self._calls: set[str] = set()
        self._uuids: set[str] = set()
        self.skip_lines = 0
        self.last_path: Path | None = None
        self.session_id: str | None = None

    async def flush(
        self,
        transcript_path: str | Path,
        session_id: str,
        *,
        call: str | None = None,
        entry: str | None = None,
        wait_s: float = 0.0,
    ) -> int:
        """Send every complete line written since the last acknowledged one.

        The CLI writes its transcript asynchronously (about 0.1 s behind), so when
        a hook fires, the line it is about may not be in the file yet. ``call``
        and ``entry`` make the flush wait, up to ``wait_s``, for that line.

        Args:
            transcript_path: The transcript file, as the hook input gives it.
            session_id: Claude session the file belongs to.
            call: Wait for the assistant message with this ``tool_use`` id.
            entry: Wait for the entry with this ``uuid``.
            wait_s: Longest wait; after it, ship what's there and log a warning.

        Returns:
            How many entries were sent.

        Raises:
            TranscriptError: A complete line isn't a JSON object.
            Superseded, Rejected, ApiUnavailable: As raised by
                ``ApiClient.post_entries``; the offset stays at the last
                acknowledged line.
        """
        path = Path(transcript_path)
        async with self._lock:
            self.last_path = path
            self.session_id = session_id
            if path not in self._offsets:
                # Only the first file is the rebuilt one; any other starts empty.
                skip = self.skip_lines if not self._offsets else 0
                self._offsets[path] = await asyncio.to_thread(_offset_after, path, skip)
            lines = await self._read_until(path, call, entry, wait_s)
            sent = 0
            for batch in _batches(lines):
                entries = [_parse(line, path) for line in batch if line.strip()]
                if entries:
                    ack = await self._api.post_entries(
                        EntryBatch(session_id=uuid.UUID(session_id), entries=entries)
                    )
                    logger.debug("Saved %d entries (%d new)", len(entries), ack.stored)
                for saved in entries:
                    self._remember(saved)
                self._offsets[path] += sum(len(line) for line in batch)
                sent += len(entries)
            return sent

    async def _read_until(
        self, path: Path, call: str | None, entry: str | None, wait_s: float
    ) -> list[bytes]:
        loop = asyncio.get_running_loop()
        started = loop.time()
        while True:
            lines = await asyncio.to_thread(
                _read_complete_lines, path, self._offsets[path]
            )
            missing = self._missing(b"".join(lines), call, entry)
            waited = loop.time() - started
            if missing is None:
                if call or entry:
                    logger.debug("Waited %.3fs for %s", waited, call or entry)
                return lines
            if waited >= wait_s:
                logger.warning(
                    "%s not in the transcript after %.1fs; saving without it",
                    missing,
                    waited,
                )
                return lines
            await asyncio.sleep(_POLL_S)

    def _missing(self, tail: bytes, call: str | None, entry: str | None) -> str | None:
        if call and call not in self._calls and f'"id":"{call}"'.encode() not in tail:
            return f"tool_use {call}"
        if (
            entry
            and entry not in self._uuids
            and f'"uuid":"{entry}"'.encode() not in tail
        ):
            return f"entry {entry}"
        return None

    def _remember(self, saved: dict[str, Any]) -> None:
        if isinstance(saved.get("uuid"), str):
            self._uuids.add(saved["uuid"])
        content = (saved.get("message") or {}).get("content")
        if isinstance(content, list):
            self._calls.update(
                block["id"]
                for block in content
                if isinstance(block, dict)
                and block.get("type") == "tool_use"
                and isinstance(block.get("id"), str)
            )


def _offset_after(path: Path, lines: int) -> int:
    """Byte offset just past the first ``lines`` complete lines of ``path``."""
    if lines == 0:
        return 0
    offset = 0
    with path.open("rb") as file:
        for _ in range(lines):
            line = file.readline()
            if not line.endswith(b"\n"):
                raise TranscriptError(
                    f"{path} has fewer than {lines} lines; expected the loaded history"
                )
            offset += len(line)
    return offset


def _read_complete_lines(path: Path, offset: int) -> list[bytes]:
    with path.open("rb") as file:
        file.seek(offset)
        data = file.read()
    end = data.rfind(b"\n") + 1
    return data[:end].splitlines(keepends=True)


def _batches(lines: list[bytes]) -> list[list[bytes]]:
    """Group lines into batches of at most ``MAX_ENTRY_BATCH_BYTES``.

    A line larger than the limit gets a batch of its own.
    """
    batches: list[list[bytes]] = []
    current: list[bytes] = []
    size = 0
    for line in lines:
        if current and size + len(line) > MAX_ENTRY_BATCH_BYTES:
            batches.append(current)
            current, size = [], 0
        current.append(line)
        size += len(line)
    if current:
        batches.append(current)
    return batches


def _parse(line: bytes, path: Path) -> dict[str, Any]:
    try:
        entry = json.loads(line)
    except json.JSONDecodeError as exc:
        raise TranscriptError(f"{path} has a line that isn't JSON") from exc
    if not isinstance(entry, dict):
        raise TranscriptError(f"{path} has a line that isn't a JSON object")
    return entry

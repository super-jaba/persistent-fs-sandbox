"""Pure helpers for Claude Code transcript entries: keys, kinds and encoding."""

import hashlib
import json
import uuid
from collections.abc import Mapping
from typing import Any

from core.infra.database.tables import EntryKind

# Entries whose JSON is larger are stored in Blob, not inline in Postgres.
INLINE_PAYLOAD_LIMIT = 256 * 1024


def entry_key(entry: Mapping[str, Any]) -> str:
    """Return the key an entry is deduplicated by within its conversation.

    Args:
        entry: Transcript object as the CLI wrote it.

    Returns:
        The entry's ``uuid`` in canonical form, or the sha256 hex of its canonical
        JSON when it has no valid one. Either is safe as part of a blob path.
    """
    value = entry.get("uuid")
    if isinstance(value, str):
        try:
            return str(uuid.UUID(value))
        except ValueError:
            pass
    canonical = json.dumps(
        entry, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


def entry_kind(entry: Mapping[str, Any]) -> EntryKind:
    """Classify a transcript entry, so readers can filter without parsing it.

    Args:
        entry: Transcript object as the CLI wrote it.

    Returns:
        The kind. Compaction markers are checked first, then meta and sidechain
        entries, then the message type; anything unrecognised is ``other``.
    """
    entry_type = entry.get("type")
    if entry_type == "system" and entry.get("subtype") == "compact_boundary":
        return EntryKind.COMPACT_BOUNDARY
    if entry.get("isCompactSummary"):
        return EntryKind.COMPACT_SUMMARY
    if entry.get("isMeta") or entry.get("isSidechain"):
        return EntryKind.META
    if entry_type == "assistant":
        return EntryKind.ASSISTANT
    if entry_type == "user":
        return EntryKind.TOOL_RESULT if _has_tool_result(entry) else EntryKind.USER
    return EntryKind.OTHER


def encode_entry(entry: Mapping[str, Any]) -> bytes:
    """Serialise an entry the way it is measured and stored in Blob.

    Args:
        entry: Transcript object.

    Returns:
        Compact UTF-8 JSON.
    """
    return json.dumps(entry, separators=(",", ":"), ensure_ascii=False).encode()


def stores_inline(encoded: bytes) -> bool:
    """Decide whether an encoded entry goes in Postgres or in Blob.

    Args:
        encoded: Output of ``encode_entry``.

    Returns:
        True if it fits under ``INLINE_PAYLOAD_LIMIT`` and JSONB can hold it. JSONB
        rejects the NUL character, which binary tool output can contain.
    """
    return len(encoded) <= INLINE_PAYLOAD_LIMIT and b"\\u0000" not in encoded


def payload_path(conversation_id: uuid.UUID, key: str) -> str:
    """Return where a large entry is stored in the transcripts container.

    Args:
        conversation_id: Id of the entry's conversation.
        key: The entry's ``entry_key``.

    Returns:
        ``<conversation_id>/<key>.json``.
    """
    return f"{conversation_id}/{key}.json"


def _has_tool_result(entry: Mapping[str, Any]) -> bool:
    message = entry.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    return isinstance(content, list) and any(
        isinstance(block, dict) and block.get("type") == "tool_result"
        for block in content
    )

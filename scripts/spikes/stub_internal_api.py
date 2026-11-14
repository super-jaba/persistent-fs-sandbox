"""Stub of the API's /internal routes, for running the sandbox runner locally.

Throwaway test double until the real routes land in apps/api; not product code.
Each run plays the API for ONE turn of ONE conversation:

1. It writes a turn.json (fresh turn id and token; the conversation's session id
   from the state file, if a previous turn saved one).
2. It serves the agent_protocol routes for that turn, storing entries in the
   state file (deduped by uuid, like core's ingest).
3. Restart it with the same --state for the next turn (resume).

Usage, from the repo root:

    uv run --directory backend python ../scripts/spikes/stub_internal_api.py \\
        --state /tmp/conv.json --turn-json /tmp/turn.json --prompt "Hello"
    make sandbox-run spec=/tmp/turn.json workspace=/tmp/ws

Switches for the failure-path checks:

    --fail-entries-after N  answer 503 to every entries POST after the first N
    --conflict              answer 409 to every entries POST (turn superseded)
    --empty-history         return no entries on load (history missing)
    --conflict-heartbeat    answer 409 to every heartbeat (turn being stopped)
    --conflict-start        answer 409 to the check-in (turn stopped before it started)

It logs every request, the entry types of each saved batch, and (spike 3) any
tool_result whose tool_use it hasn't received yet.
"""

import argparse
import hashlib
import json
import logging
import secrets
import time
import uuid
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import FastAPI, Header, HTTPException, Response

from agent_protocol import (
    NDJSON_MEDIA_TYPE,
    SESSION_ENTRIES,
    TURN_COMPLETE,
    TURN_ENTRIES,
    TURN_EVENTS,
    TURN_HEARTBEAT,
    TURN_START,
    EntryAck,
    EntryBatch,
    EventBatch,
    TurnResult,
    TurnSpec,
)

logger = logging.getLogger("stub")


def build_app(args: argparse.Namespace) -> FastAPI:
    state_path = Path(args.state)
    state: dict[str, Any] = (
        json.loads(state_path.read_text())
        if state_path.exists()
        else {"conversation_id": str(uuid.uuid4()), "session_id": None, "entries": []}
    )
    turn_id = uuid.uuid4()
    token = secrets.token_urlsafe(32)
    # Running once the runner checks in, as in the API.
    turn = {"status": "starting", "entry_posts": 0}
    keys = {_key(entry) for entry in state["entries"]}
    tool_uses = {
        block["id"]
        for entry in state["entries"]
        for block in _blocks(entry)
        if block.get("type") == "tool_use"
    }
    started = time.monotonic()

    spec = TurnSpec(
        turn_id=turn_id,
        conversation_id=uuid.UUID(state["conversation_id"]),
        prompt=args.prompt,
        session_id=uuid.UUID(state["session_id"]) if state["session_id"] else None,
        api_base_url=args.base_url,  # pyright: ignore[reportArgumentType]
        token=token,  # pyright: ignore[reportArgumentType]
        max_turns=args.max_turns,
        timeout_s=args.timeout_s,
    )
    Path(args.turn_json).write_text(spec.model_dump_json(indent=2))
    logger.info(
        "Turn %s written to %s (%s, %d saved entries)",
        turn_id,
        args.turn_json,
        f"resume {state['session_id']}" if state["session_id"] else "first turn",
        len(state["entries"]),
    )

    def save() -> None:
        state_path.write_text(json.dumps(state))

    def check(authorization: str | None, path_turn_id: uuid.UUID | None = None) -> None:
        if authorization != f"Bearer {token}":
            raise HTTPException(401, "bad turn token")
        if path_turn_id is not None and path_turn_id != turn_id:
            raise HTTPException(404, "unknown turn")

    def stamp() -> str:
        return f"+{time.monotonic() - started:7.2f}s"

    app = FastAPI()

    @app.post(TURN_START, status_code=204)
    async def start(
        turn_id: uuid.UUID, authorization: str | None = Header(None)
    ) -> None:
        check(authorization, turn_id)
        if args.conflict_start or turn["status"] not in ("starting", "running"):
            logger.info("%s check-in -> 409", stamp())
            raise HTTPException(409, "turn stopped before it started")
        turn["status"] = "running"
        logger.info("%s check-in", stamp())

    @app.get(SESSION_ENTRIES)
    async def load(session_id: uuid.UUID, authorization: str | None = Header(None)):
        check(authorization)
        if turn["status"] != "running":
            raise HTTPException(401, "turn not running")
        entries = (
            []
            if args.empty_history or str(session_id) != state["session_id"]
            else state["entries"]
        )
        logger.info("%s load %s -> %d entries", stamp(), session_id, len(entries))
        body = "".join(json.dumps(entry) + "\n" for entry in entries)
        return Response(body, media_type=NDJSON_MEDIA_TYPE)

    @app.post(TURN_ENTRIES)
    async def ingest(
        turn_id: uuid.UUID, batch: EntryBatch, authorization: str | None = Header(None)
    ) -> EntryAck:
        check(authorization, turn_id)
        turn["entry_posts"] += 1
        if turn["status"] != "running" or args.conflict:
            logger.info("%s entries -> 409", stamp())
            raise HTTPException(409, "turn not running")
        if (
            args.fail_entries_after is not None
            and turn["entry_posts"] > args.fail_entries_after
        ):
            logger.info("%s entries -> 503 (post %d)", stamp(), turn["entry_posts"])
            raise HTTPException(503, "simulated outage")
        session_id = str(batch.session_id)
        if state["session_id"] is None:
            state["session_id"] = session_id
        elif state["session_id"] != session_id:
            logger.error("%s session mismatch: %s", stamp(), session_id)
            raise HTTPException(422, "session mismatch")
        stored = []
        for entry in batch.entries:
            for block in _blocks(entry):
                if block.get("type") == "tool_use":
                    tool_uses.add(block["id"])
                elif (
                    block.get("type") == "tool_result"
                    and block.get("tool_use_id") not in tool_uses
                ):
                    logger.warning(
                        "%s SPIKE 3: tool_result for unseen tool_use %s",
                        stamp(),
                        block.get("tool_use_id"),
                    )
            key = _key(entry)
            if key not in keys:
                keys.add(key)
                state["entries"].append(entry)
                stored.append(_describe(entry))
        save()
        logger.info(
            "%s entries: %d sent, %d new: %s",
            stamp(),
            len(batch.entries),
            len(stored),
            ", ".join(stored),
        )
        return EntryAck(stored=len(stored))

    @app.post(TURN_COMPLETE, status_code=204)
    async def complete(
        turn_id: uuid.UUID, result: TurnResult, authorization: str | None = Header(None)
    ) -> None:
        check(authorization, turn_id)
        if turn["status"] != "running":
            raise HTTPException(409, "turn not running")
        turn["status"] = result.status.value
        logger.info("%s complete: %s", stamp(), result.model_dump_json())

    @app.post(TURN_EVENTS, status_code=204)
    async def events(
        turn_id: uuid.UUID, batch: EventBatch, authorization: str | None = Header(None)
    ) -> None:
        check(authorization, turn_id)
        logger.info("%s events: %d", stamp(), len(batch.events))

    @app.post(TURN_HEARTBEAT, status_code=204)
    async def heartbeat(
        turn_id: uuid.UUID, authorization: str | None = Header(None)
    ) -> None:
        check(authorization, turn_id)
        if args.conflict_heartbeat or turn["status"] != "running":
            raise HTTPException(409, "turn not running")
        logger.info("%s heartbeat", stamp())

    return app


def _key(entry: dict[str, Any]) -> str:
    if isinstance(entry.get("uuid"), str):
        return entry["uuid"]
    canonical = json.dumps(entry, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


def _blocks(entry: dict[str, Any]) -> list[dict[str, Any]]:
    content = (entry.get("message") or {}).get("content")
    return (
        [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []
    )


def _describe(entry: dict[str, Any]) -> str:
    kinds = [b.get("type", "?") for b in _blocks(entry)]
    return (
        f"{entry.get('type', '?')}[{'+'.join(kinds)}]"
        if kinds
        else entry.get("type", "?")
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--state", required=True, help="conversation state JSON file")
    parser.add_argument("--turn-json", required=True, help="where to write turn.json")
    parser.add_argument("--prompt", required=True)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument(
        "--base-url",
        help="URL the runner reaches the stub at (default http://HOST:PORT); "
        "e.g. http://host.docker.internal:8765 for a container",
    )
    parser.add_argument("--max-turns", type=int, default=50)
    parser.add_argument("--timeout-s", type=int, default=1800)
    parser.add_argument("--fail-entries-after", type=int)
    parser.add_argument("--conflict", action="store_true")
    parser.add_argument("--empty-history", action="store_true")
    parser.add_argument("--conflict-heartbeat", action="store_true")
    parser.add_argument("--conflict-start", action="store_true")
    args = parser.parse_args()
    args.base_url = args.base_url or f"http://{args.host}:{args.port}"
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s")
    uvicorn.run(build_app(args), host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()

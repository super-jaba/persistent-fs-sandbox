# agent-protocol

Pydantic models for the HTTP contract between the API (`apps/api` + `core`) and the runner inside the sandbox (`apps/sandbox`). Depends only on pydantic, so the runner can use it without importing `core`.

| Model | Where | Direction |
| --- | --- | --- |
| `TurnSpec` | `turn.json` on the sandbox's local disk | API → runner |
| — | `POST /internal/turns/{turn_id}/start`, no body (check in before the agent does anything; 409 means the turn was stopped first) | runner → API |
| `EntryBatch` → `EntryAck` | `POST /internal/turns/{turn_id}/entries` (save points) | runner → API |
| `TurnResult` | `POST /internal/turns/{turn_id}/complete` | runner → API |
| `EventBatch` | `POST /internal/turns/{turn_id}/events` (live stream; also the SSE payload) | runner → API → browser |
| — | `POST /internal/turns/{turn_id}/heartbeat`, no body (the runner is alive) | runner → API |
| — | `GET /internal/sessions/{session_id}/entries`, NDJSON in `seq` order (`load()`) | API → runner |

Route templates are in `agent_protocol.routes`; both sides use them, so paths can't drift.

**Responses the runner gets from `/internal`**

| Response | Runner does |
| --- | --- |
| 2xx | Saved; carry on |
| 409 | Turn no longer running (being stopped, or finished): this sandbox is a leftover. Stop at once, no retry |
| 401 / 403 | A bug (token or proxy secret). Stop and report |
| Other 4xx (e.g. 422, also for entries of another session) | Also a bug. Stop and report, no retry |
| 5xx, 429, timeout, network | Retry with backoff |

A 409 on `complete` after an attempt that may have reached the API (a timeout or 5xx once the request was sent) counts as success: that attempt most likely finished the turn and only its response was lost.

**Guarantees**

- Unknown fields are ignored, not rejected: the runner image and the API deploy separately, so either may be newer.
- Entries are passed through as the CLI wrote them; the API dedupes them, so resending is harmless. A request carries at most `MAX_ENTRY_BATCH_BYTES` of entries, except a single larger entry, which is sent alone.
- Event `seq` is strictly increasing within a turn, so resent events can be dropped. A `gap` event marks dropped ones; `turn_status` `completed`/`failed` ends the stream (`stopping` doesn't). The API also sends `liveness` in the SSE stream, never stored in it.

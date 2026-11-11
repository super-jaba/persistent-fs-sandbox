# agent-protocol

Pydantic models for the HTTP contract between the API (`apps/api` + `core`) and the runner inside the sandbox (`apps/sandbox`). Depends only on pydantic, so the runner can use it without importing `core`.

| Model | Where | Direction |
| --- | --- | --- |
| `TurnSpec` | `turn.json` on the sandbox's local disk | API → runner |
| `EntryBatch` → `EntryAck` | `POST /internal/turns/{turn_id}/entries` (save points) | runner → API |
| `TurnResult` | `POST /internal/turns/{turn_id}/complete` | runner → API |
| `EventBatch` | `POST /internal/turns/{turn_id}/events` (live stream; also the SSE payload) | runner → API → browser |
| — | `GET /internal/sessions/{session_id}/entries`, NDJSON in `seq` order (`load()`) | API → runner |

Route templates are in `agent_protocol.routes`; both sides use them, so paths can't drift.

**Responses the runner gets from `/internal`**

| Response | Runner does |
| --- | --- |
| 2xx | Saved; carry on |
| 409 | Turn no longer running: this sandbox is a leftover. Stop at once, no retry |
| 401 / 403 | A bug (token or proxy secret). Stop and report |
| 5xx, timeout, network | Retry with backoff |

**Guarantees**

- Unknown fields are ignored, not rejected: the runner image and the API deploy separately, so either may be newer.
- Entries are passed through as the CLI wrote them; the API dedupes them, so resending is harmless. A request carries at most `MAX_ENTRY_BATCH_BYTES` of entries, except a single larger entry, which is sent alone.
- Event `seq` is strictly increasing within a turn, so resent events can be dropped. A `gap` event marks dropped ones; `turn_status` `completed`/`failed` ends the stream.

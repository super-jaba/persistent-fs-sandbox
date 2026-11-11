"""Paths of the API's ``/internal`` routes, the only ones the runner calls.

Both sides use these templates: FastAPI as route paths, the runner via
``str.format``. Every call carries ``Authorization: Bearer <turn token>``; the
egress proxy adds ``X-Sandbox-Auth``.

How the runner treats responses:

- 2xx: saved; carry on.
- 409: the turn is no longer running, so this sandbox is a leftover. Stop at once,
  no retry.
- 401/403: a bug (token or proxy secret). Stop and report.
- 5xx, timeout, network error: retry with backoff.
"""

# GET: the session's saved entries as NDJSON (one entry per line, in seq order).
SESSION_ENTRIES = "/internal/sessions/{session_id}/entries"
# POST EntryBatch → EntryAck.
TURN_ENTRIES = "/internal/turns/{turn_id}/entries"
# POST TurnResult.
TURN_COMPLETE = "/internal/turns/{turn_id}/complete"
# POST EventBatch; never touches Postgres.
TURN_EVENTS = "/internal/turns/{turn_id}/events"

NDJSON_MEDIA_TYPE = "application/x-ndjson"

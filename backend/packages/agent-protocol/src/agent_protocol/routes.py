"""Paths of the API's ``/internal`` routes, the only ones the runner calls.

Both sides use these templates: FastAPI as route paths, the runner via
``str.format``. Every call carries ``Authorization: Bearer <turn token>``; the
egress proxy adds ``X-Sandbox-Auth``.

How the runner treats responses:

- 2xx: saved; carry on.
- 409: the turn is no longer running (it is being stopped, or has finished), so
  this sandbox is a leftover. Stop at once, no retry. ``TURN_ENTRIES`` answers
  409 only once the turn has finished: a save under way when it is stopped is kept.
- 401/403: a bug (token or proxy secret). Stop and report.
- Any other 4xx (e.g. 422, also sent when the entries' session isn't the
  conversation's): also a bug. Stop and report, no retry.
- 5xx, 429, timeout, network error: retry with backoff.

A 409 on ``TURN_COMPLETE`` after an attempt that may have reached the API counts as
success: that attempt most likely finished the turn and only its response was lost.
"""

# POST, no body → 204: the runner checks in, before any other call and before the
# agent does anything. A 409 means the turn was stopped before it started: exit
# without starting the agent. Safe to retry.
TURN_START = "/internal/turns/{turn_id}/start"
# GET: the session's saved entries as NDJSON (one entry per line, in seq order).
SESSION_ENTRIES = "/internal/sessions/{session_id}/entries"
# POST EntryBatch → EntryAck.
TURN_ENTRIES = "/internal/turns/{turn_id}/entries"
# POST TurnResult.
TURN_COMPLETE = "/internal/turns/{turn_id}/complete"
# POST EventBatch; never touches Postgres.
TURN_EVENTS = "/internal/turns/{turn_id}/events"
# POST, no body → 204: the runner is alive. Sent every few seconds for the whole
# turn; never touches Postgres.
TURN_HEARTBEAT = "/internal/turns/{turn_id}/heartbeat"

NDJSON_MEDIA_TYPE = "application/x-ndjson"

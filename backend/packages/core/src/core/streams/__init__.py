"""Live events of running turns: one Redis stream per turn, for the UI only.

Best-effort and short-lived: the saved transcript is the durable history. The
runner's batches and the API's status events go in; SSE clients read them out.
Runner heartbeats live here too: evidence for the recovery loop, never its schedule.
"""

from .auth import cache_turn_auth, cached_turn_auth, forget_turn_auth
from .events import (
    StreamBatch,
    liveness_batch_json,
    publish_events,
    publish_status,
    read_events,
    status_batch_json,
    stream_exists,
)
from .heartbeats import heartbeat_age, record_heartbeat

__all__ = [
    "StreamBatch",
    "cache_turn_auth",
    "cached_turn_auth",
    "forget_turn_auth",
    "heartbeat_age",
    "liveness_batch_json",
    "publish_events",
    "publish_status",
    "read_events",
    "record_heartbeat",
    "status_batch_json",
    "stream_exists",
]

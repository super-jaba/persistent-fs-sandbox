"""Live events of running turns: one Redis stream per turn, for the UI only.

Best-effort and short-lived: the saved transcript is the durable history. The
runner's batches and the API's status events go in; SSE clients read them out.
"""

from .auth import cache_turn_auth, cached_turn_auth, forget_turn_auth
from .events import (
    StreamBatch,
    publish_events,
    publish_status,
    read_events,
    status_batch_json,
    stream_exists,
)

__all__ = [
    "StreamBatch",
    "cache_turn_auth",
    "cached_turn_auth",
    "forget_turn_auth",
    "publish_events",
    "publish_status",
    "read_events",
    "status_batch_json",
    "stream_exists",
]

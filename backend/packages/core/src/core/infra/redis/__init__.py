"""Redis: live turn events (Azure Managed Redis in Azure, a local Redis in dev)."""

from .client import REDIS_SCOPE, open_redis

__all__ = ["REDIS_SCOPE", "open_redis"]

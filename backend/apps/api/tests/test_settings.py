from typing import Any

import pytest
from pydantic import ValidationError

from api.settings import Settings


def _settings(**overrides: Any) -> Settings:
    """Settings from these values, without reading apps/api/.env."""
    values: dict[str, Any] = {
        "DATABASE_URL": "postgresql+asyncpg://app:app@localhost:5432/app",
        "JWT_SECRET": "test",
        "SANDBOX_AUTH_SECRET": "test",
        "AZURE": {
            "SUBSCRIPTION_ID": "sub",
            "STORAGE_ACCOUNT": "account",
            "STORAGE_ACCOUNT_ID": "account-id",
            "SANDBOX_RESOURCE_GROUP": "rg",
            "SANDBOX_GROUP": "group",
            "SANDBOX_VOLUME_IDENTITY_ID": "identity",
        },
    }
    return Settings(_env_file=None, **values | overrides)  # pyright: ignore[reportCallIssue]


def test_launches_may_use_the_whole_pool():
    settings = _settings(LAUNCH_CONCURRENCY=10, DATABASE_POOL_SIZE=10)
    assert settings.LAUNCH_CONCURRENCY == 10


def test_launches_beyond_the_pool_are_refused():
    with pytest.raises(ValidationError, match="LAUNCH_CONCURRENCY"):
        _settings(LAUNCH_CONCURRENCY=21, DATABASE_POOL_SIZE=20)

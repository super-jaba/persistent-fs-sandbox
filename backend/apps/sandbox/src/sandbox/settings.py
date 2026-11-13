"""Runner settings, read from ``RUNNER_``-prefixed env vars."""

from pathlib import Path
from typing import Any, Literal, Self

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

type LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]


class Settings(BaseSettings):
    """How the runner behaves, from ``RUNNER_``-prefixed env vars.

    The turn itself comes from ``turn.json``. There is no ``.env`` file: in a
    sandbox the environment comes from the image and the create call. Empty
    variables count as unset.

    Attributes:
        WORKSPACE_DIR: The agent's working directory. Must stay the same for every
            turn of a conversation, since the transcript's project key is derived
            from it. ``/workspace`` in the sandbox; a local directory in dev.
        SAVE_RETRY_S: How long a call to the API is retried on 5xx, 429, timeouts
            and network errors before the runner gives up on it, in seconds.
        REQUEST_TIMEOUT_S: Timeout for each single HTTP request, in seconds.
        HEARTBEAT_INTERVAL_S: How often the runner tells the API it is alive, in
            seconds. The API probes a runner it hasn't heard from in 60 s.
        HOOK_TIMEOUT_S: Timeout the CLI gives each save-point hook, in seconds.
            Must exceed ``SAVE_RETRY_S + REQUEST_TIMEOUT_S``: a hook that times
            out is skipped, which would silently turn the save point off.
        LOG_LEVEL: Level of the runner's logs on stderr; case-insensitive.
        SANDBOX_AUTH: ``X-Sandbox-Auth`` value to send with every API call, for
            runs outside a sandbox (local dev) only. In a sandbox it stays unset:
            the egress proxy adds the header, so the runner never holds it.
    """

    model_config = SettingsConfigDict(
        env_prefix="RUNNER_", env_ignore_empty=True, extra="ignore"
    )

    WORKSPACE_DIR: Path = Path("/workspace")
    SAVE_RETRY_S: float = 30.0
    REQUEST_TIMEOUT_S: float = 30.0
    HEARTBEAT_INTERVAL_S: float = Field(default=15.0, gt=0)
    HOOK_TIMEOUT_S: float = 90.0
    LOG_LEVEL: LogLevel = "INFO"
    SANDBOX_AUTH: SecretStr | None = None

    @field_validator("LOG_LEVEL", mode="before")
    @classmethod
    def _upper_log_level(cls, value: Any) -> Any:
        return value.strip().upper() if isinstance(value, str) else value

    @model_validator(mode="after")
    def _hook_outlasts_retries(self) -> Self:
        if self.HOOK_TIMEOUT_S <= self.SAVE_RETRY_S + self.REQUEST_TIMEOUT_S:
            raise ValueError(
                "RUNNER_HOOK_TIMEOUT_S must exceed "
                "RUNNER_SAVE_RETRY_S + RUNNER_REQUEST_TIMEOUT_S"
            )
        return self

"""Runner settings, read from ``RUNNER_``-prefixed env vars."""

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Self

ENV_PREFIX = "RUNNER_"


@dataclass(frozen=True, kw_only=True)
class RunnerConfig:
    """How the runner behaves; the turn itself comes from ``turn.json``.

    Attributes:
        workspace_dir: The agent's working directory. Must stay the same for every
            turn of a conversation, since the transcript's project key is derived
            from it. ``/workspace`` in the sandbox; a local directory in dev.
        save_retry_s: How long a call to the API is retried on 5xx, 429, timeouts
            and network errors before the runner gives up on it.
        request_timeout_s: Timeout for each single HTTP request, in seconds.
        hook_timeout_s: Timeout the CLI gives each save-point hook. Must exceed
            ``save_retry_s + request_timeout_s``: a hook that times out is
            skipped, which would silently turn the save point off.
        log_level: Level of the runner's logs on stderr.
        sandbox_auth: ``X-Sandbox-Auth`` value to send with every API call, for
            runs outside a sandbox (local dev) only. In a sandbox it stays unset:
            the egress proxy adds the header, so the runner never holds it.
    """

    workspace_dir: Path = Path("/workspace")
    save_retry_s: float = 30.0
    request_timeout_s: float = 30.0
    hook_timeout_s: float = 90.0
    log_level: str = "INFO"
    sandbox_auth: str | None = field(default=None, repr=False)

    @classmethod
    def from_env(cls, environ: Mapping[str, str] = os.environ) -> Self:
        """Build the config from ``RUNNER_*`` env vars, using defaults for the rest.

        Args:
            environ: Where to read the variables from.

        Returns:
            The config, e.g. ``RUNNER_WORKSPACE_DIR=/tmp/ws`` sets ``workspace_dir``.

        Raises:
            ValueError: If a number doesn't parse, or the hook timeout isn't longer
                than the retry window plus one request.
        """
        env = {
            key.removeprefix(ENV_PREFIX).lower(): value
            for key, value in environ.items()
            if key.startswith(ENV_PREFIX)
        }
        defaults = cls()
        config = cls(
            workspace_dir=Path(env.get("workspace_dir", defaults.workspace_dir)),
            save_retry_s=float(env.get("save_retry_s", defaults.save_retry_s)),
            request_timeout_s=float(
                env.get("request_timeout_s", defaults.request_timeout_s)
            ),
            hook_timeout_s=float(env.get("hook_timeout_s", defaults.hook_timeout_s)),
            log_level=env.get("log_level", defaults.log_level).upper(),
            sandbox_auth=env.get("sandbox_auth") or None,
        )
        if config.hook_timeout_s <= config.save_retry_s + config.request_timeout_s:
            raise ValueError(
                "RUNNER_HOOK_TIMEOUT_S must exceed "
                "RUNNER_SAVE_RETRY_S + RUNNER_REQUEST_TIMEOUT_S"
            )
        return config

"""Process-wide logging setup for apps and scripts built on core."""

import logging
from typing import Literal

type LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]

LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"
# Loggers held at WARNING or above: the Azure SDK logs every HTTP request at INFO.
QUIET_LOGGERS: tuple[str, ...] = ("azure",)


def configure_logging(level: LogLevel | None) -> None:
    """Configure the root logger and quiet ``QUIET_LOGGERS``.

    Call it once, from the app's entry point. Calling it again does nothing,
    since ``logging.basicConfig`` leaves a configured root logger alone.

    Args:
        level: Root log level. If None, leave logging unconfigured, so the host
            can configure it itself.

    Example::

        configure_logging(settings.LOG_LEVEL)
    """
    if level is None:
        return
    numeric = logging.getLevelNamesMapping()[level]
    logging.basicConfig(level=numeric, format=LOG_FORMAT)
    quiet_level = max(numeric, logging.WARNING)
    for name in QUIET_LOGGERS:
        logging.getLogger(name).setLevel(quiet_level)

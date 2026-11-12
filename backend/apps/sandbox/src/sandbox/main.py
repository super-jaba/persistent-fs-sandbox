"""Entry point: ``runner <turn.json>``."""

import asyncio
import logging
import sys
from pathlib import Path

from agent_protocol import TurnSpec

from .settings import Settings
from .turn import ExitCode, run_turn

logger = logging.getLogger(__name__)

LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"


def main() -> None:
    if len(sys.argv) != 2:
        print("Usage: runner <turn.json>", file=sys.stderr)
        sys.exit(ExitCode.UNREPORTED)
    try:
        settings = Settings()
        logging.basicConfig(level=settings.LOG_LEVEL, format=LOG_FORMAT)
        spec = TurnSpec.model_validate_json(Path(sys.argv[1]).read_bytes())
    except Exception:
        logging.basicConfig(format=LOG_FORMAT)
        logger.exception("Couldn't read the turn spec or settings")
        sys.exit(ExitCode.UNREPORTED)
    sys.exit(asyncio.run(run_turn(spec, settings)))

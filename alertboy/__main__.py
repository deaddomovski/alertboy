"""Entry point: python -m alertboy"""

from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler

from .bot import build_application
from .config import ConfigError, LOG_FILE, Settings

LOG_FORMAT = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"


def setup_logging() -> None:
    formatter = logging.Formatter(LOG_FORMAT)

    console = logging.StreamHandler()
    console.setFormatter(formatter)

    # Rotate so an unattended bot cannot fill the disk.
    file_handler = RotatingFileHandler(
        LOG_FILE, maxBytes=5_000_000, backupCount=3, encoding="utf-8"
    )
    file_handler.setFormatter(formatter)

    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(console)
    root.addHandler(file_handler)

    # The HTTP client logs every poll at INFO, which drowns out everything else.
    logging.getLogger("httpx").setLevel(logging.WARNING)


def main() -> None:
    setup_logging()
    try:
        settings = Settings.from_env()
    except ConfigError as exc:
        sys.exit(f"Configuration error: {exc}")

    build_application(settings).run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()

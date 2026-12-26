"""Command-line entry point for the summary service."""

from __future__ import annotations

import argparse
import logging
import os
import signal
import sys
import threading
from pathlib import Path

from .ai import AIClient
from .config import ConfigError, Settings
from .database import DatabaseClient
from .logging_setup import configure_logging
from .service import SummaryService
from .smtp import SMTPSender
from .state import StateStore


logger = logging.getLogger(__name__)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Email an AI-written SQL Server summary every 30 minutes."
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Run once and save HTML instead of sending; use mocked AI by default.",
    )
    parser.add_argument(
        "--live-ai",
        action="store_true",
        help="Use real OpenRouter during --dry-run (consumes persistent quota).",
    )
    parser.add_argument(
        "--once", action="store_true", help="Run once instead of starting the scheduler."
    )
    parser.add_argument(
        "--env-file",
        default=os.environ.get("ENV_FILE", ".env"),
        help="Dotenv file path (default: ENV_FILE or .env).",
    )
    return parser


def _install_stop_handlers(event: threading.Event) -> None:
    def stop(_signum: int, _frame: object) -> None:
        event.set()

    for signum in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(signum, stop)
        except (ValueError, OSError):  # pragma: no cover - platform dependent
            pass


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if args.live_ai and not args.dry_run:
        parser.error("--live-ai requires --dry-run")

    try:
        from dotenv import load_dotenv
    except ImportError:
        print("Configuration error: python-dotenv is not installed", file=sys.stderr)
        return 2

    try:
        load_dotenv(Path(args.env_file))
        settings = Settings.from_env()
        live_ai = not args.dry_run or args.live_ai
        settings.validate(send=not args.dry_run, live_ai=live_ai)
        configure_logging(settings.logging)
    except ConfigError as exc:
        # ConfigError messages deliberately contain variable names, not values.
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        # Drivers, dotenv, and OS errors can contain sensitive values.
        print(f"Configuration error: {type(exc).__name__}", file=sys.stderr)
        return 2

    stop_event = threading.Event()
    _install_stop_handlers(stop_event)
    try:
        state = StateStore(settings.ai.state_file)
        if state.unhealthy:
            logger.error("Persistent AI state is unhealthy; AI will be skipped")
        database = DatabaseClient(settings.database)
        ai_client = AIClient(settings.ai, state) if live_ai else None
        smtp_sender = SMTPSender(settings.smtp) if not args.dry_run else None
        service = SummaryService(
            settings,
            database,
            state,
            ai_client=ai_client,
            smtp_sender=smtp_sender,
        )
        if args.once or args.dry_run:
            outcome = service.run_once(dry_run=args.dry_run, live_ai=live_ai)
            return 1 if outcome.status == "failed" else 0
        service.run_forever(stop_event=stop_event)
        return 0
    except KeyboardInterrupt:
        return 0
    except Exception as exc:
        logger.error("Service stopped unexpectedly (%s)", type(exc).__name__)
        return 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())

"""Run coordination, fallback behavior, and half-hour scheduling."""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from .ai import AIClient, AIError
from .config import Settings
from .database import DatabaseClient
from .emailing import EmailContent, build_email, save_dry_run_html
from .metrics import build_summary_input
from .models import SummaryInput
from .retries import retry_operation
from .smtp import SMTPSender
from .state import StateStore, StateError


logger = logging.getLogger(__name__)

MOCK_SUMMARY = (
    "[MOCK] Ringkasan AI untuk pengujian. Tidak ada analisis data yang dilakukan."
)
DRY_RUN_NOTICE = "Mode dry-run: AI dimock dan email tidak dikirim."
AI_NOTICES = {
    "provider_rate_limit": (
        "Ringkasan AI tidak tersedia karena batas permintaan penyedia tercapai. "
        "Tabel data tetap dikirim."
    ),
    "request_limit": (
        "Batas harian 48 percobaan AI tercapai. Tabel data tetap dikirim."
    ),
    "timeout": (
        "Ringkasan AI gagal karena waktu tunggu habis. Tabel data tetap dikirim."
    ),
    "empty_reply": "Ringkasan AI kosong. Tabel data tetap dikirim.",
    "invalid_reply": "Respons AI tidak valid. Tabel data tetap dikirim.",
    "state": "Penyimpanan status AI tidak tersedia. Tabel data tetap dikirim.",
    "provider_error": "Ringkasan AI gagal. Tabel data tetap dikirim.",
}


@dataclass(frozen=True, slots=True)
class RunOutcome:
    status: str
    artifact: Path | None = None


def seconds_until_next_slot(now: datetime, timezone_name: str = "Local") -> float:
    """Return seconds until the next strict :00 or :30 boundary."""

    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    if timezone_name == "UTC":
        current = now.astimezone(timezone.utc)
    else:
        current = now.astimezone()
    candidate = current.replace(minute=0, second=0, microsecond=0)
    while candidate.timestamp() <= current.timestamp():
        candidate += timedelta(minutes=30)
    return max(0.001, candidate.timestamp() - current.timestamp())


class SummaryService:
    def __init__(
        self,
        settings: Settings,
        database: DatabaseClient,
        state: StateStore,
        *,
        ai_client: AIClient | None = None,
        smtp_sender: SMTPSender | None = None,
        clock: Callable[[], datetime] | None = None,
        sleep: Callable[[float], None] | None = None,
    ) -> None:
        self.settings = settings
        self.database = database
        self.state = state
        self.ai_client = ai_client
        self.smtp_sender = smtp_sender
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._sleep = sleep or time.sleep

    @staticmethod
    def _retry_logger(operation: str) -> Callable[[int, Exception], None]:
        def log_retry(attempt: int, exc: Exception) -> None:
            logger.warning(
                "%s retry %d (%s)", operation, attempt, type(exc).__name__
            )

        return log_retry

    def _summary_for_data(
        self,
        summary_input: SummaryInput,
        fingerprint: str,
        *,
        dry_run: bool,
        live_ai: bool,
    ) -> tuple[str, str]:
        if dry_run and not live_ai:
            return MOCK_SUMMARY, DRY_RUN_NOTICE

        try:
            cached = self.state.cached_summary(fingerprint)
        except StateError as exc:
            logger.error("AI state unavailable (%s)", type(exc).__name__)
            return "", AI_NOTICES["state"]
        if cached:
            logger.info("Reusing cached AI summary")
            return cached, ""
        if self.ai_client is None:
            logger.error("Live AI is not configured")
            return "", AI_NOTICES["provider_error"]

        try:
            summary = self.ai_client.summarize(summary_input)
            # A mocked dry run never reaches this method. A live dry run uses
            # the real provider and quota but does not alter production cache.
            if not dry_run:
                self.state.save_summary(fingerprint, summary)
        except AIError as exc:
            logger.warning("AI summary unavailable (%s)", exc.reason)
            return "", AI_NOTICES.get(exc.reason, AI_NOTICES["provider_error"])
        except StateError as exc:
            logger.error("AI state unavailable (%s)", type(exc).__name__)
            return "", AI_NOTICES["state"]
        except Exception as exc:
            # Do not log provider response bodies or request payloads.
            logger.error("AI summary failed (%s)", type(exc).__name__)
            return "", AI_NOTICES["provider_error"]
        return summary, ""

    def _run_once(self, *, dry_run: bool, live_ai: bool) -> RunOutcome:
        now = self._clock()
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        logger.info("Run started (dry_run=%s)", dry_run)

        try:
            table = retry_operation(
                self.database.fetch,
                retries=self.settings.database.retries,
                backoff_seconds=self.settings.database.retry_backoff_seconds,
                sleep=self._sleep,
                on_retry=self._retry_logger("Database"),
            )
        except Exception as exc:
            logger.error(
                "Database operation failed after retries (%s)", type(exc).__name__
            )
            return RunOutcome("failed")

        if not table.rows:
            logger.info("No rows returned; skipping run")
            return RunOutcome("skipped_no_rows")

        try:
            summary_input = build_summary_input(
                table.columns,
                table.rows,
                sum_columns=self.settings.database.sum_columns,
                date_column=self.settings.database.date_column or None,
            )
            fingerprint = summary_input.fingerprint
        except Exception as exc:
            logger.error("Could not calculate figures (%s)", type(exc).__name__)
            return RunOutcome("failed")

        summary, notice = self._summary_for_data(
            summary_input,
            fingerprint,
            dry_run=dry_run,
            live_ai=live_ai,
        )
        sender = self.settings.smtp.from_address or "dry-run@example.invalid"
        recipients = self.settings.smtp.recipients or ("dry-run@example.invalid",)
        subject = (
            f"Ringkasan {self.settings.database.full_table_name} — "
            f"{now.astimezone(timezone.utc):%Y-%m-%d %H:%M} UTC"
        )
        content: EmailContent = build_email(
            table=table,
            summary=summary,
            notice=notice,
            subject=subject,
            sender=sender,
            recipients=recipients,
            generated_at=now,
        )

        if dry_run:
            try:
                artifact = save_dry_run_html(
                    content, self.settings.dry_run_directory, now
                )
            except Exception as exc:
                logger.error("Could not save dry-run HTML (%s)", type(exc).__name__)
                return RunOutcome("failed")
            logger.info("Dry-run HTML saved (%s)", artifact)
            return RunOutcome("dry_run", artifact)

        if self.smtp_sender is None:
            logger.error("SMTP sender is not configured")
            return RunOutcome("failed")
        try:
            retry_operation(
                lambda: self.smtp_sender.send(content.message),
                retries=self.settings.smtp.retries,
                backoff_seconds=self.settings.smtp.retry_backoff_seconds,
                sleep=self._sleep,
                on_retry=self._retry_logger("SMTP"),
            )
        except Exception as exc:
            logger.error(
                "SMTP operation failed after retries (%s)", type(exc).__name__
            )
            return RunOutcome("failed")
        logger.info("Email sent (rows=%d)", table.row_count)
        return RunOutcome("sent")

    def run_once(self, *, dry_run: bool = False, live_ai: bool = False) -> RunOutcome:
        """Run once and convert unexpected failures into a failed outcome."""

        try:
            return self._run_once(dry_run=dry_run, live_ai=live_ai)
        except Exception as exc:
            # Never include exception text: drivers/SDKs can include connection
            # strings, headers, or row values in their messages.
            logger.error("Run failed unexpectedly (%s)", type(exc).__name__)
            return RunOutcome("failed")

    def run_forever(
        self, *, once: bool = False, stop_event: threading.Event | None = None
    ) -> None:
        """Run at startup and sequentially at each next half-hour boundary."""

        if once:
            self.run_once()
            return
        event = stop_event or threading.Event()
        self.run_once()
        while not event.is_set():
            delay = seconds_until_next_slot(
                self._clock(), self.settings.schedule_timezone
            )
            logger.info("Next scheduled run in %.1f seconds", delay)
            if event.wait(delay):
                break
            self.run_once()

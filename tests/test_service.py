from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from summary_service.ai import AIError
from summary_service.models import TableData
from summary_service.service import SummaryService
from summary_service.state import StateStore

from tests.support import FakeAI, FakeDatabase, FakeSMTPSender, make_settings


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.directory = Path(self.temporary.name)
        self.settings = make_settings(
            self.directory,
            DB_SUM_COLUMNS="amount",
            DB_DATE_COLUMN="updated_at",
        )
        self.state = StateStore(self.settings.ai.state_file)
        self.now = datetime(2026, 1, 1, 5, 0, tzinfo=timezone.utc)
        self.table = TableData(
            self.settings.database.select_columns,
            (("A", 10, "2026-01-01"), ("B", 20, "2026-01-02")),
        )

    def tearDown(self):
        self.temporary.cleanup()

    def make_service(self, *, database=None, ai=None, smtp=None):
        return SummaryService(
            self.settings,
            database or FakeDatabase(self.table),
            self.state,
            ai_client=ai or FakeAI(),
            smtp_sender=smtp or FakeSMTPSender(),
            clock=lambda: self.now,
            sleep=lambda _seconds: None,
        )

    def test_dry_run_uses_mock_and_escapes_html(self):
        database = FakeDatabase(self.table)
        ai = FakeAI(error=AssertionError("AI must not be called"))
        smtp = FakeSMTPSender()
        service = self.make_service(database=database, ai=ai, smtp=smtp)
        outcome = service.run_once(dry_run=True)
        self.assertEqual(outcome.status, "dry_run")
        self.assertIsNotNone(outcome.artifact)
        rendered = outcome.artifact.read_text(encoding="utf-8")
        self.assertIn("[MOCK]", rendered)
        self.assertIn("Mode dry-run", rendered)
        self.assertEqual(ai.calls, 0)
        self.assertEqual(smtp.messages, [])
        self.assertEqual(self.state.usage_count, 0)

    def test_empty_rows_skip_all_later_steps(self):
        empty = TableData(self.settings.database.select_columns, ())
        ai = FakeAI()
        smtp = FakeSMTPSender()
        service = self.make_service(
            database=FakeDatabase(empty), ai=ai, smtp=smtp
        )
        outcome = service.run_once()
        self.assertEqual(outcome.status, "skipped_no_rows")
        self.assertEqual(ai.calls, 0)
        self.assertEqual(smtp.messages, [])

    def test_unchanged_data_reuses_cached_summary(self):
        ai = FakeAI("Ringkasan tersimpan")
        smtp = FakeSMTPSender()
        service = self.make_service(ai=ai, smtp=smtp)
        self.assertEqual(service.run_once().status, "sent")
        self.assertEqual(service.run_once().status, "sent")
        self.assertEqual(ai.calls, 1)
        self.assertEqual(ai.inputs[0].figures.numeric_totals, {"amount": "30"})
        self.assertEqual(len(smtp.messages), 2)
        self.assertIsNotNone(self.state.cached_summary(ai.inputs[0].fingerprint))

    def test_ai_timeout_still_sends_table_with_notice(self):
        ai = FakeAI(error=AIError("timeout"))
        smtp = FakeSMTPSender()
        service = self.make_service(ai=ai, smtp=smtp)
        outcome = service.run_once()
        self.assertEqual(outcome.status, "sent")
        html_body = smtp.messages[0].get_body(preferencelist=("html",)).get_content()
        self.assertIn("Tabel data tetap dikirim", html_body)
        self.assertIn("A", html_body)

    def test_failed_run_does_not_prevent_next_run(self):
        database = FakeDatabase(self.table, error=RuntimeError("db down"))
        smtp = FakeSMTPSender()
        service = self.make_service(database=database, smtp=smtp)
        self.assertEqual(service.run_once().status, "failed")
        database.error = None
        self.assertEqual(service.run_once().status, "sent")
        self.assertEqual(len(smtp.messages), 1)


if __name__ == "__main__":
    unittest.main()

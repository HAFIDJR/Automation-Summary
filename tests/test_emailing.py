from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from summary_service.emailing import build_email, render_html, save_dry_run_html
from summary_service.models import TableData


class EmailTests(unittest.TestCase):
    def setUp(self):
        self.table = TableData(
            ("name", "amount"),
            (("<script>alert(1)</script>", Decimal("12.50")),),
        )
        self.now = datetime(2026, 1, 1, tzinfo=timezone.utc)

    def test_html_escapes_summary_headers_and_rows(self):
        rendered = render_html(
            self.table,
            summary="<b>Ringkasan</b> & detail",
            notice="<img src=x onerror=alert(1)>",
            subject="<subject>",
        )
        self.assertNotIn("<script>alert(1)</script>", rendered)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", rendered)
        self.assertIn("&lt;b&gt;Ringkasan&lt;/b&gt;", rendered)
        self.assertIn("&lt;img src=x onerror=alert(1)&gt;", rendered)
        self.assertIn("12.50", rendered)

    def test_mime_and_dry_run_file(self):
        content = build_email(
            table=self.table,
            summary="Ringkasan",
            notice="",
            subject="Ringkasan uji",
            sender="from@example.test",
            recipients=("to@example.test",),
            generated_at=self.now,
        )
        self.assertEqual(content.message["Subject"], "Ringkasan uji")
        self.assertTrue(content.message.is_multipart())
        with tempfile.TemporaryDirectory() as directory:
            first = save_dry_run_html(content, directory, self.now)
            second = save_dry_run_html(content, directory, self.now)
            self.assertNotEqual(first, second)
            self.assertIn("Ringkasan", first.read_text(encoding="utf-8"))

    def test_header_injection_is_rejected(self):
        with self.assertRaises(ValueError):
            build_email(
                table=self.table,
                summary="",
                notice="",
                subject="bad\nBcc: victim@example.test",
                sender="from@example.test",
                recipients=("to@example.test",),
                generated_at=self.now,
            )


if __name__ == "__main__":
    unittest.main()

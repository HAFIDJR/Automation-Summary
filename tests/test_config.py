from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from summary_service.config import ConfigError
from summary_service.database import build_query

from tests.support import make_settings


class ConfigTests(unittest.TestCase):
    def test_valid_settings_and_parameterized_limit(self):
        with tempfile.TemporaryDirectory() as directory:
            settings = make_settings(Path(directory))
            settings.validate(send=True, live_ai=True)
            query = build_query(settings.database)
            self.assertIn("SELECT TOP (?)", query.sql)
            self.assertIn("[name], [amount], [updated_at]", query.sql)
            self.assertIn("ORDER BY [updated_at] DESC", query.sql)
            self.assertEqual(query.params, (2,))

    def test_dry_run_does_not_require_live_secrets(self):
        with tempfile.TemporaryDirectory() as directory:
            settings = make_settings(
                Path(directory),
                OPENROUTER_API_KEY="",
                SMTP_HOST="",
                SMTP_USERNAME="",
                SMTP_PASSWORD="",
                SMTP_FROM="",
                SMTP_TO="",
            )
            settings.validate(send=False, live_ai=False)

    def test_unsafe_identifier_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(ConfigError):
                make_settings(Path(directory), DB_TABLE="dbo.Sales; DROP TABLE x")

    def test_order_column_must_be_selected(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(ConfigError):
                make_settings(Path(directory), DB_ORDER_BY="secret_col DESC")

    def test_whitespace_only_required_value_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(ConfigError):
                make_settings(Path(directory), DB_SERVER="   ")

    def test_password_is_not_in_settings_repr(self):
        with tempfile.TemporaryDirectory() as directory:
            settings = make_settings(Path(directory))
            self.assertNotIn("db-secret", repr(settings))
            self.assertNotIn("openrouter-secret", repr(settings))
            self.assertNotIn("smtp-secret", repr(settings))


if __name__ == "__main__":
    unittest.main()

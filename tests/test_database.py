from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from summary_service.database import DatabaseClient

from tests.support import make_settings


class FakeCursor:
    def __init__(self) -> None:
        self.executed = None
        self.closed = False

    def execute(self, sql, *params):
        self.executed = (sql, params)
        return self

    def fetchall(self):
        return [("A", 10, "2026-01-01")]

    def close(self):
        self.closed = True


class FakeConnection:
    def __init__(self) -> None:
        self.timeout = None
        self.cursor_instance = FakeCursor()
        self.closed = False

    def cursor(self):
        return self.cursor_instance

    def close(self):
        self.closed = True


class DatabaseTests(unittest.TestCase):
    def test_fetch_uses_selected_columns_limit_and_timeouts(self):
        with tempfile.TemporaryDirectory() as directory:
            settings = make_settings(Path(directory))
            connection = FakeConnection()
            captured = {}

            def factory(connection_string, *, timeout):
                captured["connection_string"] = connection_string
                captured["timeout"] = timeout
                return connection

            client = DatabaseClient(settings.database, connection_factory=factory)
            result = client.fetch()
            self.assertEqual(result.row_count, 1)
            self.assertEqual(connection.timeout, 30)
            self.assertEqual(captured["timeout"], 5)
            sql, params = connection.cursor_instance.executed
            self.assertIn("SELECT TOP (?)", sql)
            self.assertEqual(params, (2,))
            self.assertTrue(connection.cursor_instance.closed)
            self.assertTrue(connection.closed)
            self.assertNotIn("db-secret", repr(result))


if __name__ == "__main__":
    unittest.main()

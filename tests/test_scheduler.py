from __future__ import annotations

import unittest
from datetime import datetime, timezone

from summary_service.service import seconds_until_next_slot


class SchedulerTests(unittest.TestCase):
    def test_next_half_hour_boundaries(self):
        cases = [
            (datetime(2026, 1, 1, 5, 10, tzinfo=timezone.utc), 1200),
            (datetime(2026, 1, 1, 5, 30, tzinfo=timezone.utc), 1800),
            (datetime(2026, 1, 1, 5, 0, tzinfo=timezone.utc), 1800),
            (datetime(2026, 1, 1, 5, 40, tzinfo=timezone.utc), 1200),
        ]
        for now, expected in cases:
            with self.subTest(now=now):
                self.assertEqual(seconds_until_next_slot(now, "UTC"), expected)


if __name__ == "__main__":
    unittest.main()

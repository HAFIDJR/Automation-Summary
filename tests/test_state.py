from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from summary_service.state import DAILY_AI_ATTEMPT_LIMIT, StateError, StateStore


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 1, 1, tzinfo=timezone.utc)

    def __call__(self) -> datetime:
        return self.now


class StateTests(unittest.TestCase):
    def test_quota_persists_and_resets_at_utc_midnight(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "state.json"
            clock = Clock()
            store = StateStore(path, clock=clock)
            for _ in range(DAILY_AI_ATTEMPT_LIMIT):
                self.assertTrue(store.claim_attempt())
            self.assertFalse(store.claim_attempt())
            self.assertEqual(store.usage_count, DAILY_AI_ATTEMPT_LIMIT)

            restarted = StateStore(path, clock=clock)
            self.assertFalse(restarted.claim_attempt())
            clock.now += timedelta(days=1)
            self.assertTrue(restarted.claim_attempt())
            self.assertEqual(restarted.usage_count, 1)

    def test_summary_cache_survives_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "state.json"
            store = StateStore(path)
            store.save_summary("abc123", "Ringkasan tersimpan")
            restarted = StateStore(path)
            self.assertEqual(restarted.cached_summary("abc123"), "Ringkasan tersimpan")
            self.assertIsNone(restarted.cached_summary("different"))

    def test_two_instances_share_quota_and_cache(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "state.json"
            first = StateStore(path)
            second = StateStore(path)
            self.assertTrue(first.claim_attempt())
            self.assertTrue(second.claim_attempt())
            self.assertEqual(StateStore(path).usage_count, 2)
            first.save_summary("shared", "Cached summary")
            self.assertEqual(second.cached_summary("shared"), "Cached summary")

    def test_corrupt_state_fails_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "state.json"
            path.write_text("{not json", encoding="utf-8")
            store = StateStore(path)
            self.assertTrue(store.unhealthy)
            with self.assertRaises(StateError):
                store.claim_attempt()


if __name__ == "__main__":
    unittest.main()

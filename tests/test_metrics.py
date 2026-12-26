from __future__ import annotations

import unittest
from datetime import date, datetime, timezone
from decimal import Decimal

from summary_service.metrics import build_summary_input
from summary_service.models import display_value, serialize_value


class MetricsTests(unittest.TestCase):
    def test_local_figures_and_fingerprint(self):
        result = build_summary_input(
            ("name", "amount", "quantity", "note", "updated_at"),
            (
                ("A", Decimal("10.50"), 2, None, datetime(2026, 1, 2, tzinfo=timezone.utc)),
                ("B", 5, None, "text", date(2026, 1, 3)),
                ("C", None, None, None, None),
                ("D", None, 4, "not numeric", None),
            ),
        )
        self.assertEqual(result.figures.row_count, 4)
        self.assertEqual(result.figures.numeric_totals["amount"], "15.50")
        self.assertEqual(result.figures.numeric_totals["quantity"], "6")
        self.assertNotIn("note", result.figures.numeric_totals)
        self.assertEqual(result.figures.latest_timestamp, "2026-01-03")
        self.assertNotEqual(
            result.fingerprint,
            build_summary_input(("name", "amount"), (("A", 10),)).fingerprint,
        )

    def test_mixed_type_column_is_not_summed(self):
        result = build_summary_input(
            ("value",), ((1,), ("two",), (None,))
        )
        self.assertEqual(result.figures.numeric_totals, {})
        self.assertEqual(serialize_value(float("nan")), "nan")
        self.assertEqual(display_value(None), "")


if __name__ == "__main__":
    unittest.main()

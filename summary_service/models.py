"""Data structures shared by the database, AI, and email layers."""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import Decimal
from typing import Any


@dataclass(frozen=True, slots=True)
class TableData:
    """A read-only snapshot of the columns and rows selected from SQL Server."""

    columns: tuple[str, ...]
    rows: tuple[tuple[Any, ...], ...]

    @property
    def row_count(self) -> int:
        return len(self.rows)

    def serialized_rows(self) -> list[dict[str, Any]]:
        """Return JSON-compatible rows without exposing them to log messages."""

        return [
            {
                column: serialize_value(value)
                for column, value in zip(self.columns, row, strict=True)
            }
            for row in self.rows
        ]


@dataclass(frozen=True, slots=True)
class Figures:
    """Figures calculated locally; the AI is never asked to calculate them."""

    row_count: int
    numeric_totals: dict[str, str]
    latest_timestamp: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "row_count": self.row_count,
            "numeric_totals": dict(self.numeric_totals),
            "latest_timestamp": self.latest_timestamp,
        }


@dataclass(frozen=True, slots=True)
class SummaryInput:
    """The exact data and figures sent to the AI, plus its cache fingerprint."""

    table: TableData
    figures: Figures

    @property
    def payload(self) -> dict[str, Any]:
        return {
            "scope": "returned_rows_only",
            "columns": list(self.table.columns),
            "figures": self.figures.as_dict(),
            "rows": self.table.serialized_rows(),
        }

    @property
    def fingerprint(self) -> str:
        canonical = json.dumps(
            self.payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def serialize_value(value: Any) -> Any:
    """Convert a database value to a JSON-safe value without guessing meaning."""

    if value is None or isinstance(value, (bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else str(value)
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, bytes):
        # Binary contents are not useful to the summarizer and should not be
        # copied into a prompt or an email accidentally.
        return f"<binary:{len(value)} bytes>"
    return str(value)


def display_value(value: Any) -> str:
    """Convert a value to text for the HTML table; escaping happens later."""

    if value is None:
        return ""
    if isinstance(value, bytes):
        return f"<binary:{len(value)} bytes>"
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    return str(value)

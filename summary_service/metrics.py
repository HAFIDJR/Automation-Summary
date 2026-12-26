"""Local calculations for the figures supplied to the summarizer."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any, Iterable, Sequence

from .models import Figures, SummaryInput, TableData


def _decimal_value(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    if not isinstance(value, (int, float, Decimal)):
        return None
    try:
        result = value if isinstance(value, Decimal) else Decimal(str(value))
    except (ValueError, ArithmeticError):
        return None
    if not result.is_finite():
        return None
    return result


def _format_decimal(value: Decimal) -> str:
    if value == 0:
        value = abs(value)  # Normalize negative zero.
    return format(value, "f")


def _numeric_totals(
    columns: Sequence[str],
    rows: Sequence[Sequence[Any]],
    sum_columns: Sequence[str] | None = None,
) -> dict[str, str]:
    if sum_columns is None:
        selected = list(enumerate(columns))
    else:
        if len(set(sum_columns)) != len(sum_columns):
            raise ValueError("Sum columns must not contain duplicates")
        unknown = set(sum_columns) - set(columns)
        if unknown:
            raise ValueError("Sum columns must be selected columns")
        selected = [(columns.index(column), column) for column in sum_columns]

    totals: dict[str, str] = {}
    for index, column in selected:
        values: list[Decimal] = []
        is_numeric = True
        for row in rows:
            value = row[index]
            if value is None:
                continue
            number = _decimal_value(value)
            if number is None:
                # Do not silently sum a mixed-type column and hide bad data.
                is_numeric = False
                break
            values.append(number)
        if is_numeric and values:
            totals[column] = _format_decimal(sum(values, Decimal(0)))
    return totals


def _latest_timestamp(rows: Sequence[Sequence[Any]], index: int) -> str | None:
    values: list[datetime | date] = []
    for row in rows:
        value = row[index]
        if value is None:
            continue
        if not isinstance(value, (datetime, date)):
            return None
        values.append(value)
    if not values:
        return None
    # ISO strings have a deterministic ordering for the date/datetime forms
    # returned by the ODBC driver. Keep the original precision in the value.
    return max(values, key=lambda item: item.isoformat()).isoformat()


def build_summary_input(
    columns: Sequence[str],
    rows: Iterable[Sequence[Any]],
    *,
    sum_columns: Sequence[str] | None = None,
    date_column: str | None = None,
) -> SummaryInput:
    """Build AI input using row count and explicitly selected local figures.

    ``sum_columns=None`` retains the generic auto-detection behavior for
    callers that do not provide a configuration. The service passes an empty
    tuple when totals are disabled, preventing IDs from being summed accidentally.
    """

    column_tuple = tuple(columns)
    if not column_tuple:
        raise ValueError("At least one column is required")
    if len(set(column_tuple)) != len(column_tuple):
        raise ValueError("Column names must be unique")
    row_tuple = tuple(tuple(row) for row in rows)
    for row in row_tuple:
        if len(row) != len(column_tuple):
            raise ValueError("A row does not match the selected column count")

    table = TableData(columns=column_tuple, rows=row_tuple)
    numeric_totals = _numeric_totals(column_tuple, row_tuple, sum_columns)
    latest_timestamp = None
    if date_column is not None:
        if date_column not in column_tuple:
            raise ValueError("Date column must be a selected column")
        latest_timestamp = _latest_timestamp(
            row_tuple, column_tuple.index(date_column)
        )
    else:
        for index, column in enumerate(column_tuple):
            candidate = _latest_timestamp(row_tuple, index)
            if candidate is not None and (
                latest_timestamp is None or candidate > latest_timestamp
            ):
                # The latest value is informative when there is one obvious date
                # column. If several date columns exist, use the latest overall.
                latest_timestamp = candidate

    figures = Figures(
        row_count=len(row_tuple),
        numeric_totals=numeric_totals,
        latest_timestamp=latest_timestamp,
    )
    return SummaryInput(table=table, figures=figures)

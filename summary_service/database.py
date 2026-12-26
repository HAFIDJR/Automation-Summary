"""Read-only SQL Server access through pyodbc."""

from __future__ import annotations

import re
from contextlib import suppress
from dataclasses import dataclass
from typing import Any, Callable

from .config import DatabaseSettings
from .models import TableData


_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


@dataclass(frozen=True, slots=True)
class QuerySpec:
    sql: str
    params: tuple[Any, ...]
    columns: tuple[str, ...]


def quote_identifier(identifier: str) -> str:
    if not _IDENTIFIER.fullmatch(identifier):
        raise ValueError("Unsafe SQL identifier")
    return f"[{identifier}]"


def build_query(settings: DatabaseSettings) -> QuerySpec:
    """Build a parameterized, SELECT-only query with a bounded row count."""

    selected = ", ".join(quote_identifier(column) for column in settings.select_columns)
    sql = (
        f"SELECT TOP (?) {selected} "
        f"FROM {quote_identifier(settings.table_schema)}."
        f"{quote_identifier(settings.table_name)}"
    )
    params: list[Any] = [settings.row_limit]
    where: list[str] = []
    if settings.start_date or settings.end_date:
        if not settings.date_column:
            raise ValueError("A date column is required for date filters")
        date_column = quote_identifier(settings.date_column)
        if settings.start_date:
            where.append(f"{date_column} >= ?")
            params.append(settings.start_date)
        if settings.end_date:
            where.append(f"{date_column} <= ?")
            params.append(settings.end_date)
    if where:
        sql += " WHERE " + " AND ".join(where)
    if settings.order_by:
        sql += " ORDER BY " + ", ".join(
            f"{quote_identifier(column)} {direction}"
            for column, direction in settings.order_by
        )
    return QuerySpec(
        sql=sql,
        params=tuple(params),
        columns=settings.select_columns,
    )


def _pyodbc_connect(connection_string: str, *, timeout: int) -> Any:
    try:
        import pyodbc
    except ImportError as exc:  # pragma: no cover - depends on deployment
        raise RuntimeError("pyodbc is not installed") from exc
    return pyodbc.connect(connection_string, timeout=timeout)


class DatabaseClient:
    """Fetch one snapshot and always close its ODBC resources."""

    def __init__(
        self,
        settings: DatabaseSettings,
        connection_factory: Callable[..., Any] | None = None,
    ) -> None:
        self.settings = settings
        self.query = build_query(settings)
        self._connection_factory = connection_factory or _pyodbc_connect

    def fetch(self) -> TableData:
        connection = self._connection_factory(
            self.settings.connection_string(),
            timeout=self.settings.connect_timeout_seconds,
        )
        cursor: Any | None = None
        try:
            # pyodbc applies this connection attribute to subsequently created
            # cursors as SQL_ATTR_QUERY_TIMEOUT. The connect timeout above is
            # separate and bounds establishment of the connection.
            connection.timeout = self.settings.query_timeout_seconds
            cursor = connection.cursor()
            cursor.execute(self.query.sql, *self.query.params)
            rows = cursor.fetchall()
            return TableData(
                columns=self.query.columns,
                rows=tuple(tuple(row) for row in rows),
            )
        finally:
            if cursor is not None:
                with suppress(Exception):
                    cursor.close()
            with suppress(Exception):
                connection.close()

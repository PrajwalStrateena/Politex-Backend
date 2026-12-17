"""SQL Server access. One short-lived connection per call; endpoints are plain `def`, so FastAPI runs them in its thread pool."""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date, datetime
from decimal import Decimal
from typing import Any

import pyodbc

from app.core.config import get_settings


class DatabaseUnavailable(Exception):
    """The database could not be reached."""


@contextmanager
def connect() -> Iterator[pyodbc.Connection]:
    try:
        conn = pyodbc.connect(get_settings().db_connection_string, timeout=5)
    except pyodbc.Error as error:
        raise DatabaseUnavailable(str(error)) from error
    try:
        yield conn
    finally:
        conn.close()


def _value(v: Any) -> Any:
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, datetime):
        return v.isoformat() + 'Z'
    if isinstance(v, date):
        return v.isoformat()
    return v


def query(sql: str, *params: Any) -> list[dict[str, Any]]:
    """Rows as dicts with JSON-friendly values."""
    with connect() as conn:
        cursor = conn.cursor()
        cursor.execute(sql, *params)
        columns = [c[0] for c in cursor.description]
        return [{k: _value(v) for k, v in zip(columns, row)} for row in cursor.fetchall()]


def query_one(sql: str, *params: Any) -> dict[str, Any] | None:
    rows = query(sql, *params)
    return rows[0] if rows else None


def rows_of(cursor: pyodbc.Cursor) -> list[dict[str, Any]]:
    """Rows of the cursor's current result set as dicts."""
    columns = [c[0] for c in cursor.description]
    return [{k: _value(v) for k, v in zip(columns, row)} for row in cursor.fetchall()]


@contextmanager
def transaction() -> Iterator[pyodbc.Cursor]:
    """A cursor whose statements commit together, or roll back on any error."""
    with connect() as conn:
        conn.autocommit = False
        cursor = conn.cursor()
        try:
            yield cursor
            conn.commit()
        except Exception:
            conn.rollback()
            raise


def sql_error_number(error: pyodbc.Error) -> int | None:
    """SQL Server error number from a pyodbc error, e.g. 547 (FK), 2627 (duplicate key), 50002 (THROW)."""
    import re

    match = re.search(r'\((\d{3,6})\)', ' '.join(str(a) for a in error.args))
    return int(match.group(1)) if match else None

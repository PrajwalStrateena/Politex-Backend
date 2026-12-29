"""SQL Server access. One short-lived connection per call; endpoints are plain `def`, so FastAPI runs them in its thread pool.
Every connection goes to the current office's database (app.core.tenancy), and for casework or campaign requests runs
as that purpose's database user, so the purpose wall holds in SQL Server itself (app.core.purpose)."""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date, datetime
from decimal import Decimal
from typing import Any

import pyodbc

from app.core.config import get_settings
from app.core.purpose import USERS, current_purpose
from app.core.tenancy import current_tenant


class DatabaseUnavailable(Exception):
    """The database could not be reached."""


@contextmanager
def connect() -> Iterator[pyodbc.Connection]:
    database = current_tenant().db_name
    try:
        conn = pyodbc.connect(get_settings().connection_string(database), timeout=5)
    except pyodbc.Error as error:
        raise DatabaseUnavailable(str(error)) from error
    cookie = None
    try:
        purpose = current_purpose()
        if purpose:
            # The user name is one of two fixed names, never request data
            row = conn.cursor().execute(
                f"SET NOCOUNT ON; DECLARE @c VARBINARY(8000); EXECUTE AS USER = N'{USERS[purpose]}' "
                'WITH COOKIE INTO @c; SELECT @c').fetchone()
            cookie = row[0]
        yield conn
    finally:
        try:
            if cookie is not None:
                conn.cursor().execute('REVERT WITH COOKIE = ?', cookie)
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

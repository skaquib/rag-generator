"""Read-only executors. Each one opens the database in read-only mode, so a guard bug can't write."""

from __future__ import annotations

import sqlite3
from pathlib import Path


class SqliteReadOnly:
    """Opens the file with mode=ro. Good for demos and for analytics snapshots."""

    dialect = "sqlite"

    def __init__(self, path: Path, *, timeout_s: float = 5.0) -> None:
        self._uri = f"file:{Path(path).resolve().as_posix()}?mode=ro"
        self._timeout = timeout_s

    def tables(self) -> set[str]:
        with sqlite3.connect(self._uri, uri=True) as conn:
            rows = conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        return {r[0] for r in rows}

    def describe(self, tables: set[str]) -> str:
        lines = []
        with sqlite3.connect(self._uri, uri=True) as conn:
            for t in sorted(tables):
                cols = conn.execute(f'PRAGMA table_info("{t}")').fetchall()
                lines.append(f"{t}({', '.join(c[1] + ' ' + (c[2] or 'TEXT') for c in cols)})")
        return "\n".join(lines)

    def run(self, sql: str, params: tuple = ()) -> tuple[list[str], list[tuple]]:
        with sqlite3.connect(self._uri, uri=True, timeout=self._timeout) as conn:
            cur = conn.execute(sql, params)
            cols = [d[0] for d in cur.description or []]
            return cols, cur.fetchall()


class PostgresReadOnly:
    """Runs inside a READ ONLY transaction with a statement timeout. Use a dedicated read-only role."""

    dialect = "postgres"

    def __init__(self, dsn: str, *, statement_timeout_ms: int = 5000) -> None:
        self._dsn = dsn
        self._timeout_ms = statement_timeout_ms

    def run(self, sql: str, params: tuple = ()) -> tuple[list[str], list[tuple]]:
        import psycopg
        from psycopg import sql as psql

        with psycopg.connect(self._dsn) as conn, conn.transaction():
            conn.execute("SET TRANSACTION READ ONLY")
            conn.execute(psql.SQL("SET LOCAL statement_timeout = {}").format(psql.SQL(str(int(self._timeout_ms)))))
            with conn.cursor() as cur:
                cur.execute(sql, params)
                cols = [d.name for d in cur.description or []]
                return cols, cur.fetchall()

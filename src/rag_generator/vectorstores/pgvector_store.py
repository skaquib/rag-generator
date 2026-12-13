"""pgvector backend: one shared Postgres table, every row tagged with tenant_id and kb.

Queries always carry `tenant_id = %s AND kb = %s`. Replacement of a namespace runs in one
transaction, so readers never see a half-built index.

Index note: the HNSW index is used for cosine ordering. With a selective tenant filter, an
approximate index can return fewer than k rows (it filters after the graph walk). For large
multi-tenant tables, enable pgvector's iterative scan (pgvector >= 0.8) or partition by tenant.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

import numpy as np

from .base import VectorRecord, VectorStoreError

_TABLE_RE = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")


def sql_delete_ns(tbl):
    from psycopg import sql

    return sql.SQL("DELETE FROM {tbl} WHERE tenant_id = %s AND kb = %s").format(tbl=tbl)


def sql_insert(tbl):
    from psycopg import sql

    return sql.SQL(
        "INSERT INTO {tbl} (tenant_id, kb, chunk_id, source, embedding) VALUES (%s, %s, %s, %s, %s)"
    ).format(tbl=tbl)


def sql_query(tbl):
    from psycopg import sql

    return sql.SQL(
        "SELECT chunk_id, 1 - (embedding <=> %s) AS score FROM {tbl} "
        "WHERE tenant_id = %s AND kb = %s ORDER BY embedding <=> %s LIMIT %s"
    ).format(tbl=tbl)


class PgVectorStore:
    name = "pgvector"

    def __init__(self, dsn: str, table: str = "rag_vectors", *, ef_search: int = 100) -> None:
        if not _TABLE_RE.match(table):
            raise VectorStoreError("Invalid table name")
        self._dsn = dsn
        self._table = table
        self._ef_search = ef_search
        self._conn = None
        self._dim: int | None = None

    # ---- connection and schema -------------------------------------------------------------
    def _connect(self):
        if self._conn is None:
            try:
                import psycopg
                from pgvector.psycopg import register_vector
            except ImportError as exc:  # pragma: no cover - exercised only without the extra installed
                raise VectorStoreError("Install the pgvector extra: pip install 'psycopg[binary]' pgvector") from exc
            try:
                self._conn = psycopg.connect(self._dsn, autocommit=True)
            except psycopg.Error as exc:
                raise VectorStoreError("Could not connect to the vector database") from exc
            register_vector(self._conn)
        return self._conn

    @property
    def _tbl(self):
        from psycopg import sql

        return sql.Identifier(self._table)

    def _ensure_schema(self, dim: int) -> None:
        from psycopg import sql

        if self._dim == dim:
            return
        conn = self._connect()
        conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
        conn.execute(
            sql.SQL(
                """CREATE TABLE IF NOT EXISTS {tbl} (
                    tenant_id text NOT NULL,
                    kb        text NOT NULL,
                    chunk_id  text NOT NULL,
                    source    text NOT NULL,
                    embedding vector({dim}) NOT NULL,
                    PRIMARY KEY (tenant_id, kb, chunk_id))"""
            ).format(tbl=self._tbl, dim=sql.SQL(str(int(dim))))
        )
        conn.execute(
            sql.SQL("CREATE INDEX IF NOT EXISTS {idx} ON {tbl} USING hnsw (embedding vector_cosine_ops)").format(
                idx=sql.Identifier(f"{self._table}_hnsw"), tbl=self._tbl)
        )
        conn.execute(
            sql.SQL("CREATE INDEX IF NOT EXISTS {idx} ON {tbl} (tenant_id, kb)").format(
                idx=sql.Identifier(f"{self._table}_ns"), tbl=self._tbl)
        )
        self._dim = dim

    # ---- VectorStore API -------------------------------------------------------------------
    def replace(self, tenant: str, kb: str, dim: int, records: list[VectorRecord]) -> None:
        self._ensure_schema(dim)
        conn = self._connect()
        with conn.transaction(), conn.cursor() as cur:
            cur.execute(sql_delete_ns(self._tbl), (tenant, kb))
            if records:
                cur.executemany(
                    sql_insert(self._tbl),
                    [
                        (tenant, kb, r.chunk_id, r.source, np.asarray(r.vector, dtype=np.float32))
                        for r in records
                    ],
                )

    def _table_exists(self) -> bool:
        row = self._connect().execute("SELECT to_regclass(%s)", (self._table,)).fetchone()
        return row is not None and row[0] is not None

    def query(self, tenant: str, kb: str, vector: Sequence[float], k: int) -> list[tuple[str, float]]:
        if not self._table_exists():
            return []  # nothing has been written yet, so nothing can match
        conn = self._connect()
        q = np.asarray(vector, dtype=np.float32)
        with conn.transaction(), conn.cursor() as cur:
            from psycopg import sql

            cur.execute(sql.SQL("SET LOCAL hnsw.ef_search = {}").format(sql.SQL(str(int(self._ef_search)))))
            cur.execute(sql_query(self._tbl),
                        (q, tenant, kb, q, int(k)))
            return [(row[0], float(row[1])) for row in cur.fetchall()]

    def drop(self, tenant: str, kb: str) -> None:
        if not self._table_exists():
            return
        conn = self._connect()
        conn.execute(sql_delete_ns(self._tbl), (tenant, kb))

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

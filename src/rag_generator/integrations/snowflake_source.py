"""Load documents from a Snowflake query, one page per row, so the same chunking and indexing apply.

Use a dedicated role with SELECT on a curated view. The query is parameterised; table names come
from configuration, never from user input.
"""

from __future__ import annotations

from collections.abc import Iterable

from ..loaders import Page


def pages_from_rows(columns: list[str], rows: Iterable[tuple], *, text_column: str, source_column: str) -> list[Page]:
    try:
        t_idx = columns.index(text_column)
        s_idx = columns.index(source_column)
    except ValueError as exc:
        raise ValueError("configured text or source column is missing from the query result") from exc
    pages = []
    for row in rows:
        text = row[t_idx]
        if text is None or not str(text).strip():
            continue
        pages.append(Page(text=str(text), source=str(row[s_idx]), page=None))
    return pages


def load_from_snowflake(conn, query: str, *, text_column: str, source_column: str) -> list[Page]:
    """`conn` is a snowflake.connector connection. Imported lazily so the core has no Snowflake dependency."""
    with conn.cursor() as cur:
        cur.execute(query)
        columns = [d[0].lower() for d in cur.description]
        rows = cur.fetchall()
    return pages_from_rows(columns, rows, text_column=text_column.lower(), source_column=source_column.lower())

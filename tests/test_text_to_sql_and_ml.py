import sqlite3

import pytest

from rag_generator.ml import anomalies, holt_forecast
from rag_generator.text_to_sql import SqliteReadOnly, SqlRejected, answer_with_sql, guard_sql


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "shop.db"
    with sqlite3.connect(path) as c:
        c.executescript(
            """
            CREATE TABLE orders (id TEXT, total REAL, status TEXT, created_at TEXT);
            CREATE TABLE customers (id TEXT, name TEXT, phone TEXT);
            INSERT INTO orders VALUES ('A1', 120.0, 'PAID', '2026-12-01'), ('A2', 80.5, 'REFUNDED', '2026-12-02');
            INSERT INTO customers VALUES ('C1', 'Asha', '9999999999');
            """
        )
    return path


class _Scripted:
    name = "scripted"

    def __init__(self, *replies):
        self.replies = list(replies)

    def complete(self, system, messages, **_):
        return self.replies.pop(0)


@pytest.mark.parametrize("sql", [
    "DELETE FROM orders",
    "UPDATE orders SET total = 0",
    "DROP TABLE orders",
    "SELECT 1; DROP TABLE orders",
    "SELECT * FROM customers",  # not on the allowlist
    "SELECT * FROM orders WHERE id IN (SELECT id FROM customers)",  # subquery reaches a blocked table
])
def test_guard_rejects_unsafe_or_out_of_scope_sql(sql):
    with pytest.raises(SqlRejected):
        guard_sql(sql, {"orders"}, dialect="sqlite")


def test_guard_allows_select_and_enforces_row_limit():
    out = guard_sql("SELECT status, COUNT(*) FROM orders GROUP BY status", {"orders"}, dialect="sqlite", max_rows=50)
    assert out.sql.upper().endswith("LIMIT 50")
    assert out.tables == {"orders"}


def test_read_only_executor_cannot_write(db):
    ex = SqliteReadOnly(db)
    cols, rows = ex.run("SELECT COUNT(*) AS n FROM orders")
    assert cols == ["n"] and rows == [(2,)]
    with pytest.raises(sqlite3.OperationalError):
        ex.run("INSERT INTO orders VALUES ('X', 1, 'PAID', '2026-12-03')")


def test_answer_with_sql_end_to_end(db):
    reply = '{"sql": "SELECT status, COUNT(*) AS n FROM orders GROUP BY status", "explanation": "count"}'
    llm = _Scripted(reply)
    out = answer_with_sql("How many orders by status?", SqliteReadOnly(db), llm)
    assert out["columns"] == ["status", "n"]
    assert sorted(out["rows"]) == [("PAID", 1), ("REFUNDED", 1)]


def test_answer_with_sql_refuses_model_that_tries_to_write(db):
    llm = _Scripted('{"sql": "DELETE FROM orders WHERE id = \'A1\'"}', '{"sql": "DELETE FROM orders"}')
    with pytest.raises(SqlRejected):
        answer_with_sql("remove order A1", SqliteReadOnly(db), llm)


def test_holt_forecast_tracks_a_trend():
    series = [100 + 2 * i for i in range(60)]
    out = holt_forecast(series, horizon=5, holdout=7)
    assert out["forecast"][0] == pytest.approx(220, abs=2.5)
    assert out["forecast"][-1] > out["forecast"][0]
    assert out["holdout_mae"] < 1.0


def test_holt_forecast_needs_enough_history():
    with pytest.raises(ValueError):
        holt_forecast([1, 2, 3], holdout=7)


def test_anomaly_detection_flags_spike_and_ignores_noise():
    series = [50, 52, 49, 51, 50, 53, 48, 50, 400, 51, 49]
    assert anomalies(series) == [8]
    assert anomalies([10, 10, 10, 10, 10]) == []


def test_postgres_executor_refuses_writes_live():
    import os

    import pytest

    dsn = os.environ.get("RAG_TEST_PGVECTOR_DSN")
    if not dsn:
        pytest.skip("set RAG_TEST_PGVECTOR_DSN to run the live read-only executor test")
    import psycopg

    from rag_generator.text_to_sql.executor import PostgresReadOnly

    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS ro_probe (id int)")
        conn.execute("INSERT INTO ro_probe VALUES (1)")
    ex = PostgresReadOnly(dsn, statement_timeout_ms=500)
    cols, rows = ex.run("SELECT id FROM ro_probe LIMIT 5")
    assert cols == ["id"] and rows
    with pytest.raises(psycopg.Error):
        ex.run("INSERT INTO ro_probe VALUES (2)")
    with pytest.raises(psycopg.Error):
        ex.run("SELECT pg_sleep(2)")  # longer than the 500 ms statement timeout

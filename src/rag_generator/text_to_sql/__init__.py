"""Natural language to SQL over a read-only database, with validation at each step."""

from __future__ import annotations

from pydantic import BaseModel, Field

from ..llm import ChatClient, complete_structured
from .executor import PostgresReadOnly, SqliteReadOnly
from .guard import SqlRejected, guard_sql

__all__ = ["SqlPlan", "answer_with_sql", "PostgresReadOnly", "SqliteReadOnly", "SqlRejected", "guard_sql"]

SYSTEM = (
    "You write one read-only SQL SELECT that answers the user's question using only the tables and "
    "columns listed. Put the SQL in the sql field. Do not write anything except SELECT."
)


class SqlPlan(BaseModel):
    sql: str = Field(min_length=6, max_length=4000)
    explanation: str = Field(default="", max_length=300)


def answer_with_sql(question: str, executor, llm: ChatClient, *, max_rows: int = 200):
    tables = executor.tables() if hasattr(executor, "tables") else set()
    schema = executor.describe(tables) if hasattr(executor, "describe") else ""
    plan = complete_structured(llm, SqlPlan, SYSTEM + "\nSchema:\n" + schema, question, max_tokens=600)
    guarded = guard_sql(plan.sql, tables, dialect=executor.dialect, max_rows=max_rows)
    cols, rows = executor.run(guarded.sql)
    return {"sql": guarded.sql, "columns": cols, "rows": rows, "explanation": plan.explanation}

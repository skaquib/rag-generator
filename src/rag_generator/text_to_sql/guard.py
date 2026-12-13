"""SQL guardrails. Every generated query passes these checks before it touches a database.

  * exactly one statement
  * the statement is a SELECT (or UNION of SELECTs)
  * no write, DDL, transaction, or utility nodes anywhere in the tree
  * every table referenced is on the allowlist (CTE names are allowed as local aliases)
  * a row limit is enforced

The database role used for execution should also be read-only. This guard is defence in depth,
not the only control.
"""

from __future__ import annotations

from dataclasses import dataclass

import sqlglot
from sqlglot import exp

FORBIDDEN_NODES = (
    exp.Insert, exp.Update, exp.Delete, exp.Merge, exp.Create, exp.Drop, exp.Alter,
    exp.TruncateTable, exp.Command, exp.Transaction, exp.Commit, exp.Rollback, exp.Set,
)


class SqlRejected(ValueError):
    pass


@dataclass(frozen=True)
class GuardedSql:
    sql: str
    tables: frozenset[str]


def guard_sql(raw: str, allowed_tables: set[str], *, dialect: str = "postgres", max_rows: int = 200) -> GuardedSql:
    if not raw or len(raw) > 4000:
        raise SqlRejected("empty or oversized query")
    try:
        statements = sqlglot.parse(raw, read=dialect)
    except sqlglot.errors.ParseError as exc:
        raise SqlRejected("query does not parse") from exc
    statements = [s for s in statements if s is not None]
    if len(statements) != 1:
        raise SqlRejected("exactly one statement is allowed")
    tree = statements[0]

    if not isinstance(tree, (exp.Select, exp.Union)):
        raise SqlRejected("only SELECT queries are allowed")
    for node in tree.walk():
        candidate = node[0] if isinstance(node, tuple) else node
        if isinstance(candidate, FORBIDDEN_NODES):
            raise SqlRejected(f"{type(candidate).__name__} is not allowed")

    cte_names = {cte.alias_or_name.lower() for cte in tree.find_all(exp.CTE)}
    referenced: set[str] = set()
    for table in tree.find_all(exp.Table):
        name = table.name.lower()
        if not name:
            continue
        if name in cte_names and not table.db:
            continue
        if name not in {t.lower() for t in allowed_tables}:
            raise SqlRejected(f"table '{table.name}' is not available to this assistant")
        referenced.add(name)

    if tree.args.get("limit") is None:
        tree = tree.limit(max_rows)
    else:
        limit_expr = tree.args["limit"]
        value = limit_expr.expression.this if hasattr(limit_expr, "expression") else None
        if value is not None and str(value).isdigit() and int(str(value)) > max_rows:
            tree = tree.limit(max_rows)
    return GuardedSql(tree.sql(dialect=dialect), frozenset(referenced))

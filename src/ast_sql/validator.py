"""SQLGlot AST validator and sanitizer for read-only analytical queries."""

from __future__ import annotations

from dataclasses import dataclass, field

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError

from ast_sql.dataset import ALLOWED_TABLES

_FORBIDDEN_NODE_NAMES = (
    "Drop",
    "Delete",
    "Insert",
    "Update",
    "Create",
    "Alter",
    "TruncateTable",
    "Merge",
    "Copy",
    "Command",
    "Set",
    "Pragma",
    "Attach",
    "Detach",
    "Use",
    "Commit",
    "Rollback",
    "Transaction",
    "Grant",
    "Revoke",
    "LoadData",
    "Export",
    "Analyze",
    "Vacuum",
    "Cache",
    "Refresh",
    "Install",
    "Load",
)

FORBIDDEN_EXPRESSION_TYPES: tuple[type[exp.Expression], ...] = tuple(
    cls for name in _FORBIDDEN_NODE_NAMES if (cls := getattr(exp, name, None)) is not None
)

ALLOWED_ROOT_TYPES: tuple[type[exp.Expression], ...] = (
    exp.Select,
    exp.Union,
    exp.Intersect,
    exp.Except,
    exp.Subquery,
)

FORBIDDEN_FUNCTIONS: frozenset[str] = frozenset(
    {
        "read_csv",
        "read_csv_auto",
        "read_parquet",
        "read_json",
        "read_json_auto",
        "read_ndjson",
        "read_text",
        "read_blob",
        "read_xlsx",
        "csv_scan",
        "parquet_scan",
        "json_scan",
        "glob",
        "http_get",
        "http_post",
        "getenv",
        "system",
        "duckdb_secrets",
        "duckdb_settings",
        "duckdb_tables",
        "duckdb_columns",
        "duckdb_databases",
        "duckdb_extensions",
        "duckdb_functions",
        "duckdb_views",
        "query",
        "query_table",
        "iceberg_scan",
        "delta_scan",
        "postgres_scan",
        "sqlite_scan",
        "mysql_scan",
        "dbgen",
        "tpch_queries",
        "current_setting",
    }
)


@dataclass(frozen=True)
class ValidationResult:
    is_valid: bool
    sanitized_sql: str | None = None
    tables_accessed: list[str] = field(default_factory=list)
    reason: str = "OK"
    limit_applied: int | None = None


class SQLASTValidator:
    """Validates and sanitizes SQL queries at the AST level before DB execution."""

    def __init__(
        self,
        allowed_tables: frozenset[str] = ALLOWED_TABLES,
        max_rows: int = 100,
    ) -> None:
        self.allowed_tables = frozenset(t.lower() for t in allowed_tables)
        self.max_rows = max_rows

    def validate(self, sql: str) -> ValidationResult:
        if not sql or not sql.strip():
            return ValidationResult(is_valid=False, reason="Empty SQL query.")

        try:
            parsed = sqlglot.parse(sql, read="duckdb")
        except ParseError as exc:
            return ValidationResult(is_valid=False, reason=f"SQL parse error: {exc}")

        statements = [stmt for stmt in parsed if stmt is not None]
        if len(statements) == 0:
            return ValidationResult(is_valid=False, reason="No executable SQL statement found.")
        if len(statements) > 1:
            return ValidationResult(
                is_valid=False,
                reason=f"Multi-statement SQL is forbidden (found {len(statements)} statements).",
            )

        root = statements[0]
        if not isinstance(root, ALLOWED_ROOT_TYPES):
            return ValidationResult(
                is_valid=False,
                reason=f"Only read-only SELECT queries are allowed (got {type(root).__name__}).",
            )

        # Collect CTE names so they aren't flagged as unknown tables
        cte_names: set[str] = set()
        for cte in root.find_all(exp.CTE):
            alias = cte.alias_or_name
            if alias:
                cte_names.add(alias.lower())

        tables_accessed: list[str] = []

        # Walk entire AST to enforce node, function, and table policies
        for node in root.walk():
            if isinstance(node, FORBIDDEN_EXPRESSION_TYPES):
                return ValidationResult(
                    is_valid=False,
                    reason=f"Forbidden SQL operation: {type(node).__name__}.",
                )

            if isinstance(node, exp.Anonymous):
                func_name = node.name.lower()
                if func_name in FORBIDDEN_FUNCTIONS:
                    return ValidationResult(
                        is_valid=False,
                        reason=f"Forbidden function call: {func_name}().",
                    )

            if isinstance(node, exp.Func):
                func_sql_name = node.sql_name().lower()
                if func_sql_name in FORBIDDEN_FUNCTIONS:
                    return ValidationResult(
                        is_valid=False,
                        reason=f"Forbidden function call: {func_sql_name}().",
                    )

            if isinstance(node, exp.Table):
                # Block DuckDB string-literal file scans like FROM '/etc/passwd'
                if isinstance(node.this, exp.Literal):
                    return ValidationResult(
                        is_valid=False,
                        reason=f"Direct file/literal table scan is forbidden: {node.this.sql()}.",
                    )

                # Block table-valued functions disguised as Table nodes
                if isinstance(node.this, (exp.Anonymous, exp.Func)):
                    fn_name = (
                        node.this.name.lower()
                        if isinstance(node.this, exp.Anonymous)
                        else node.this.sql_name().lower()
                    )
                    if fn_name in FORBIDDEN_FUNCTIONS:
                        return ValidationResult(
                            is_valid=False,
                            reason=f"Forbidden table function: {fn_name}().",
                        )

                catalog = node.catalog.lower() if node.catalog else ""
                db = node.db.lower() if node.db else ""
                if catalog or (db and db != "main"):
                    qual = ".".join(p for p in (catalog, db, node.name) if p)
                    return ValidationResult(
                        is_valid=False,
                        reason=f"Cross-schema or system catalog access is forbidden: {qual}.",
                    )

                table_name = node.name.lower()
                if not table_name:
                    return ValidationResult(is_valid=False, reason="Unresolved table reference.")

                if table_name not in cte_names:
                    if table_name not in self.allowed_tables:
                        return ValidationResult(
                            is_valid=False,
                            reason=f"Unauthorized table access: '{table_name}'.",
                        )
                    if table_name not in tables_accessed:
                        tables_accessed.append(table_name)

        # Enforce row cap via AST LIMIT injection / clamping
        limit_applied = self._enforce_limit(root)
        sanitized_sql = root.sql(dialect="duckdb")

        return ValidationResult(
            is_valid=True,
            sanitized_sql=sanitized_sql,
            tables_accessed=tables_accessed,
            reason="OK",
            limit_applied=limit_applied,
        )

    def _enforce_limit(self, root: exp.Expression) -> int:
        """Ensure top-level query has a LIMIT <= self.max_rows."""
        target = root.this if isinstance(root, exp.Subquery) else root
        limit_node = target.args.get("limit")

        if limit_node is None:
            target.set("limit", exp.Limit(expression=exp.Literal.number(self.max_rows)))
            return self.max_rows

        limit_expr = limit_node.expression
        if isinstance(limit_expr, exp.Literal) and limit_expr.is_int:
            val = int(limit_expr.this)
            if 0 <= val <= self.max_rows:
                return val

        # Clamp oversized or non-literal LIMIT (e.g., LIMIT 10000 or LIMIT ALL)
        limit_node.set("expression", exp.Literal.number(self.max_rows))
        return self.max_rows

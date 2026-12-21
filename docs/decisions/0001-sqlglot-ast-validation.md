# ADR 0001: SQLGlot AST Validation Over Regex Filtering

## Context
LLMs can emit valid-looking SQL that hides destructive operations behind comments, subqueries, multi-statement semicolons, or dialect-specific functions (`read_csv('/etc/passwd')`). Regex blocklists are brittle and routinely bypassed via whitespace, comments, or nested expressions.

## Decision
Parse every generated query into a DuckDB-dialect Abstract Syntax Tree using `sqlglot` and walk the entire tree:
- Reject any query with `!= 1` statement.
- Require root node in `{Select, Union, Intersect, Except, Subquery}`.
- Block DDL/DML/utility node types, dangerous table/file functions, and string-literal `FROM '/path'` scans.
- Enforce a CTE-aware table allowlist and clamp/inject `LIMIT <= MAX_ROWS`.

## Consequences
- Zero-trust SQL sanitization independent of LLM prompt compliance.
- Slightly stricter than raw DuckDB (e.g., `DESCRIBE`/`EXPLAIN` are blocked alongside `PRAGMA`).

# Security Policy

## Threat Model

This project treats the LLM as **untrusted**. Prompt instructions are never relied upon as a security boundary. All enforcement happens at two independent layers:
1. **SQLGlot AST Validation** (`src/ast_sql/validator.py`) — blocks DDL/DML, multi-statements, unauthorized tables, system catalogs, and file/network functions, and enforces `LIMIT <= MAX_ROWS`.
2. **Hardened DuckDB Sandbox** (`src/ast_sql/sandbox.py`) — opens the database `read_only=True`, sets `enable_external_access = false`, locks configuration (`lock_configuration = true`), caps threads/memory, and enforces wall-clock query timeouts.

## Reporting a Vulnerability

If you discover a SQL AST bypass, sandbox escape, or dependency vulnerability, please **do not** open a public issue. Instead, report it privately via GitHub Security Advisories (`Security -> Advisories -> New draft security advisory`) with a minimal reproducible SQL or HTTP payload.

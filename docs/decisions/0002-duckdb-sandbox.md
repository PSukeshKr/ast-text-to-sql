# ADR 0002: Hardened Read-Only DuckDB Sandbox

## Context
DuckDB is an in-process analytical engine, **not** a security sandbox by default. With default settings, a `SELECT` query can read local files (`read_csv('/etc/passwd')`), fetch remote files, or `ATTACH` external databases.

## Decision
Treat DuckDB as Layer 2 defense-in-depth:
- Open database files with `read_only=True`.
- Immediately execute `SET enable_external_access = false`, `SET lock_configuration = true`, `SET threads = 2`, and `SET memory_limit = '256MB'`.
- Wrap execution in a `threading.Timer` calling `conn.interrupt()` on timeout.

## Consequences
- Even if an AST bypass were ever discovered, DuckDB itself rejects local/remote file reads and configuration tampering (`87.5%` standalone block rate on our 16-case injection suite).
- Requires Layer 1 (AST allowlist) to block valid read-only queries against restricted tables (`internal_audit_logs`, `information_schema`).

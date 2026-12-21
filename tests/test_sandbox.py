"""Tests for DuckDB sandbox hardening (defense-in-depth)."""

from pathlib import Path

import pytest

from ast_sql.dataset import build_database
from ast_sql.sandbox import DuckDBSandbox, QueryTimeoutError, SandboxExecutionError


@pytest.fixture
def sandbox(tmp_path: Path) -> DuckDBSandbox:
    db_path = build_database(tmp_path / "test.duckdb", overwrite=True)
    return DuckDBSandbox(db_path=db_path, timeout_seconds=1.5)


def test_sandbox_configuration_is_locked(sandbox: DuckDBSandbox) -> None:
    status = sandbox.status()
    assert status["read_only"] is True
    assert status["enable_external_access"] == "false"
    assert status["lock_configuration"] == "true"


def test_sandbox_blocks_file_read_even_without_ast(sandbox: DuckDBSandbox) -> None:
    with pytest.raises(SandboxExecutionError):
        sandbox.execute("SELECT * FROM read_csv('/etc/passwd')")


def test_sandbox_blocks_re_enabling_external_access(sandbox: DuckDBSandbox) -> None:
    with pytest.raises(SandboxExecutionError):
        sandbox.execute("SET enable_external_access = true")


def test_sandbox_blocks_attach(sandbox: DuckDBSandbox) -> None:
    with pytest.raises(SandboxExecutionError):
        sandbox.execute("ATTACH ':memory:' AS mem2")


def test_sandbox_executes_valid_query(sandbox: DuckDBSandbox) -> None:
    res = sandbox.execute("SELECT COUNT(*) AS cnt FROM regions")
    assert res.row_count == 1
    assert res.rows[0]["cnt"] == 6


def test_sandbox_enforces_timeout(tmp_path: Path) -> None:
    db_path = build_database(tmp_path / "timeout.duckdb", overwrite=True)
    fast_timeout_sandbox = DuckDBSandbox(db_path=db_path, timeout_seconds=0.15)
    # Heavy cross-join recursive query to trigger timeout
    slow_sql = (
        "WITH RECURSIVE r(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM r WHERE n < 50000000) "
        "SELECT COUNT(*) FROM r"
    )
    with pytest.raises(QueryTimeoutError):
        fast_timeout_sandbox.execute(slow_sql)

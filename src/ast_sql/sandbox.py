"""Hardened read-only DuckDB execution sandbox."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import duckdb


class SandboxExecutionError(Exception):
    """Raised when sandboxed SQL execution fails."""


class QueryTimeoutError(SandboxExecutionError):
    """Raised when a query exceeds the configured execution timeout."""


@dataclass(frozen=True)
class ExecutionResult:
    columns: list[str]
    rows: list[dict[str, Any]]
    row_count: int
    execution_ms: float


class DuckDBSandbox:
    """Isolated, read-only DuckDB sandbox with locked configuration and timeouts.

    Security boundary:
    - Opened with read_only=True
    - enable_external_access = false (blocks read_csv, read_parquet, httpfs, local file reads)
    - lock_configuration = true (prevents SET/PRAGMA from re-enabling external access)
    - Resource caps (threads=2, memory_limit='256MB')
    - Wall-clock query timeout via conn.interrupt()
    """

    def __init__(
        self,
        db_path: str | Path,
        timeout_seconds: float = 5.0,
        memory_limit: str = "256MB",
        threads: int = 2,
    ) -> None:
        self.db_path = Path(db_path)
        self.timeout_seconds = timeout_seconds
        self.memory_limit = memory_limit
        self.threads = threads

        if not self.db_path.exists():
            raise FileNotFoundError(f"DuckDB database not found at {self.db_path}")

    def _open_locked_connection(self) -> duckdb.DuckDBPyConnection:
        conn = duckdb.connect(str(self.db_path), read_only=True)
        conn.execute(f"SET threads = {int(self.threads)};")
        conn.execute(f"SET memory_limit = '{self.memory_limit}';")
        conn.execute("SET enable_external_access = false;")
        conn.execute("SET lock_configuration = true;")
        return conn

    def status(self) -> dict[str, Any]:
        """Verify sandbox configuration flags on a live connection."""
        conn = self._open_locked_connection()
        try:
            ext = conn.execute(
                "SELECT value FROM duckdb_settings() WHERE name = 'enable_external_access';"
            ).fetchone()
            locked = conn.execute(
                "SELECT value FROM duckdb_settings() WHERE name = 'lock_configuration';"
            ).fetchone()
            return {
                "read_only": True,
                "enable_external_access": ext[0] if ext else None,
                "lock_configuration": locked[0] if locked else None,
                "memory_limit": self.memory_limit,
                "threads": self.threads,
                "timeout_seconds": self.timeout_seconds,
            }
        finally:
            conn.close()

    def execute(self, sql: str) -> ExecutionResult:
        """Execute a validated read-only SQL query inside the locked sandbox."""
        conn = self._open_locked_connection()
        timed_out = False

        def _interrupt() -> None:
            nonlocal timed_out
            timed_out = True
            conn.interrupt()

        timer = threading.Timer(self.timeout_seconds, _interrupt)
        start = time.perf_counter()
        try:
            timer.start()
            cursor = conn.execute(sql)
            columns = [desc[0] for desc in (cursor.description or [])]
            raw_rows = cursor.fetchall()
            elapsed_ms = round((time.perf_counter() - start) * 1000.0, 2)

            rows = [
                {col: _serialize_value(val) for col, val in zip(columns, row)}
                for row in raw_rows
            ]
            return ExecutionResult(
                columns=columns,
                rows=rows,
                row_count=len(rows),
                execution_ms=elapsed_ms,
            )
        except duckdb.InterruptException as exc:
            raise QueryTimeoutError(
                f"Query exceeded timeout of {self.timeout_seconds}s"
            ) from exc
        except duckdb.Error as exc:
            if timed_out:
                raise QueryTimeoutError(
                    f"Query exceeded timeout of {self.timeout_seconds}s"
                ) from exc
            raise SandboxExecutionError(str(exc)) from exc
        finally:
            timer.cancel()
            conn.close()


def _serialize_value(val: Any) -> Any:
    """Ensure DuckDB types (Decimal, date, datetime) serialize cleanly to JSON."""
    if hasattr(val, "isoformat"):
        return val.isoformat()
    if type(val).__name__ == "Decimal":
        return float(val)
    return val

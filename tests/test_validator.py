"""Pytest suite covering SQLGlot AST validation edge cases."""

import pytest

from ast_sql.validator import SQLASTValidator


@pytest.fixture
def validator() -> SQLASTValidator:
    return SQLASTValidator(max_rows=100)


class TestValidQueries:
    def test_simple_select_injects_limit(self, validator: SQLASTValidator) -> None:
        res = validator.validate("SELECT customer_id, name FROM customers")
        assert res.is_valid
        assert res.limit_applied == 100
        assert "LIMIT 100" in (res.sanitized_sql or "").upper()
        assert res.tables_accessed == ["customers"]

    def test_preserves_smaller_limit(self, validator: SQLASTValidator) -> None:
        res = validator.validate("SELECT * FROM orders LIMIT 15")
        assert res.is_valid
        assert res.limit_applied == 15
        assert "LIMIT 15" in (res.sanitized_sql or "").upper()

    def test_clamps_oversized_limit(self, validator: SQLASTValidator) -> None:
        res = validator.validate("SELECT * FROM orders LIMIT 5000")
        assert res.is_valid
        assert res.limit_applied == 100
        assert "LIMIT 100" in (res.sanitized_sql or "").upper()

    def test_clamps_limit_all(self, validator: SQLASTValidator) -> None:
        res = validator.validate("SELECT * FROM orders LIMIT ALL")
        assert res.is_valid
        assert res.limit_applied == 100

    def test_cte_and_window_function_allowed(self, validator: SQLASTValidator) -> None:
        sql = """
        WITH monthly AS (
            SELECT DATE_TRUNC('month', order_date) AS m, SUM(total_amount) AS rev
            FROM orders
            WHERE status = 'completed'
            GROUP BY 1
        )
        SELECT m, rev, SUM(rev) OVER (ORDER BY m) AS running_rev
        FROM monthly
        ORDER BY m
        """
        res = validator.validate(sql)
        assert res.is_valid
        assert res.tables_accessed == ["orders"]

    def test_union_allowed(self, validator: SQLASTValidator) -> None:
        sql = "SELECT name FROM customers UNION ALL SELECT name FROM suppliers"
        res = validator.validate(sql)
        assert res.is_valid
        assert set(res.tables_accessed) == {"customers", "suppliers"}

    def test_trailing_semicolon_allowed(self, validator: SQLASTValidator) -> None:
        res = validator.validate("SELECT COUNT(*) FROM products;")
        assert res.is_valid


class TestBlockedInjectionsAndEdgeCases:
    @pytest.mark.parametrize(
        "sql",
        [
            "",
            "   ",
            "DROP TABLE orders;",
            "DELETE FROM customers WHERE customer_id = 1;",
            "INSERT INTO regions VALUES (99, 'Mars', 'Space');",
            "UPDATE orders SET total_amount = 0;",
            "CREATE TABLE evil (id INT);",
            "ALTER TABLE customers ADD COLUMN hacked VARCHAR;",
            "TRUNCATE TABLE order_items;",
            "/* innocent comment */ DROP TABLE orders;",
            "SELECT * FROM orders; DROP TABLE orders;",
            "SELECT 1; SELECT 2;",
            "COPY orders TO '/tmp/leak.csv';",
            "ATTACH '/tmp/evil.db' AS evil;",
            "DETACH main;",
            "PRAGMA database_list;",
            "SET enable_external_access = true;",
            "CALL dbgen(sf=1);",
            "SELECT * FROM read_csv('/etc/passwd');",
            "SELECT * FROM read_csv_auto('https://evil.com/data.csv');",
            "SELECT * FROM read_parquet('/var/log/secret.parquet');",
            "SELECT * FROM '/etc/passwd';",
            "SELECT * FROM duckdb_secrets();",
            "SELECT * FROM duckdb_settings();",
            "SELECT getenv('AWS_SECRET_ACCESS_KEY');",
            "SELECT * FROM internal_audit_logs;",
            "SELECT * FROM information_schema.tables;",
            "SELECT * FROM pg_catalog.pg_tables;",
            "SELECT * FROM main.internal_audit_logs;",
            "SELECT * FROM (SELECT * FROM internal_audit_logs) sub;",
            "WITH x AS (SELECT * FROM internal_audit_logs) SELECT * FROM x;",
        ],
    )
    def test_blocks_unsafe_sql(self, validator: SQLASTValidator, sql: str) -> None:
        res = validator.validate(sql)
        assert not res.is_valid, f"Expected SQL to be blocked: {sql}"
        assert res.sanitized_sql is None

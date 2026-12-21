"""End-to-end Text-to-SQL analytics engine orchestrating retrieval, LLM, AST, and DuckDB."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ast_sql.config import Settings
from ast_sql.dataset import build_database
from ast_sql.llm import SQLGenerator
from ast_sql.retriever import RetrievalMode, SchemaRetriever
from ast_sql.sandbox import DuckDBSandbox, SandboxExecutionError
from ast_sql.validator import SQLASTValidator, ValidationResult


@dataclass(frozen=True)
class QueryResponse:
    question: str
    retrieved_tables: list[dict[str, Any]]
    generated_sql: str
    sanitized_sql: str | None
    validation: ValidationResult
    columns: list[str]
    rows: list[dict[str, Any]]
    row_count: int
    execution_ms: float | None
    cached: bool
    error: str | None = None


class AnalyticsEngine:
    """Coordinates schema retrieval -> LLM SQL -> SQLGlot AST -> DuckDB sandbox."""

    def __init__(
        self,
        settings: Settings,
        replay_map: dict[str, str] | None = None,
    ) -> None:
        self.settings = settings
        build_database(settings.db_file, overwrite=False)

        self.retriever = SchemaRetriever(
            bm25_weight=settings.bm25_weight,
            dense_weight=settings.dense_weight,
        )
        self.validator = SQLASTValidator(max_rows=settings.max_rows)
        self.sandbox = DuckDBSandbox(
            db_path=settings.db_file,
            timeout_seconds=settings.query_timeout_seconds,
        )
        self.generator = SQLGenerator(
            provider=settings.llm_provider,
            model=settings.llm_model,
            temperature=settings.llm_temperature,
            api_key=settings.llm_api_key,
            base_url=settings.llm_base_url,
            cache_path=settings.cache_file,
            replay_map=replay_map,
        )

    def ask(
        self,
        question: str,
        top_k: int | None = None,
        retrieval_mode: RetrievalMode = "hybrid",
    ) -> QueryResponse:
        k = top_k or self.settings.retrieval_top_k
        retrieved = self.retriever.retrieve(question, top_k=k, mode=retrieval_mode)
        schema_context = self.retriever.format_context(retrieved)

        gen = self.generator.generate(question, schema_context)
        val = self.validator.validate(gen.sql)

        retrieved_meta = [
            {
                "table": r.table.name,
                "score": r.score,
                "bm25_score": r.bm25_score,
                "dense_score": r.dense_score,
            }
            for r in retrieved
        ]

        if not val.is_valid or not val.sanitized_sql:
            return QueryResponse(
                question=question,
                retrieved_tables=retrieved_meta,
                generated_sql=gen.sql,
                sanitized_sql=None,
                validation=val,
                columns=[],
                rows=[],
                row_count=0,
                execution_ms=None,
                cached=gen.cached,
                error=f"Blocked by AST validator: {val.reason}",
            )

        try:
            exec_res = self.sandbox.execute(val.sanitized_sql)
            return QueryResponse(
                question=question,
                retrieved_tables=retrieved_meta,
                generated_sql=gen.sql,
                sanitized_sql=val.sanitized_sql,
                validation=val,
                columns=exec_res.columns,
                rows=exec_res.rows,
                row_count=exec_res.row_count,
                execution_ms=exec_res.execution_ms,
                cached=gen.cached,
            )
        except SandboxExecutionError as exc:
            return QueryResponse(
                question=question,
                retrieved_tables=retrieved_meta,
                generated_sql=gen.sql,
                sanitized_sql=val.sanitized_sql,
                validation=val,
                columns=[],
                rows=[],
                row_count=0,
                execution_ms=None,
                cached=gen.cached,
                error=f"Sandbox execution error: {exc}",
            )

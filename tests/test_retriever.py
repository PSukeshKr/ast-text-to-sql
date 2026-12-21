"""Tests for hybrid BM25 + dense schema retriever."""

from ast_sql.retriever import SchemaRetriever


def test_hybrid_retriever_finds_relevant_tables() -> None:
    retriever = SchemaRetriever()
    hits = retriever.retrieve("What is total revenue by region for completed orders?", top_k=3)
    names = [h.table.name for h in hits]
    assert "orders" in names
    assert "regions" in names


def test_retriever_modes_return_ordered_results() -> None:
    retriever = SchemaRetriever()
    for mode in ("bm25", "dense", "hybrid"):
        hits = retriever.retrieve("supplier rating and product category", top_k=4, mode=mode)
        assert len(hits) == 4
        scores = [h.score for h in hits]
        assert scores == sorted(scores, reverse=True)


def test_format_context_includes_ddl_and_fk() -> None:
    retriever = SchemaRetriever()
    hits = retriever.retrieve("order items quantity product", top_k=2)
    ctx = retriever.format_context(hits)
    assert "CREATE TABLE" in ctx
    assert "FK:" in ctx

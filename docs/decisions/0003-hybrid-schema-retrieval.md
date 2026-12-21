# ADR 0003: Hybrid BM25 + Signed N-gram Dense Schema Retrieval

## Context
Full-schema prompting breaks down as table counts grow, while pure lexical search (BM25) misses morphological variants (`region` vs `regions`) and pure dense embeddings can miss exact column/foreign-key identifiers.

## Decision
Index each table's description, foreign keys, and DDL using both `BM25Okapi` (with snake_case splitting and simple singularization) and a zero-dependency 256-dim signed character n-gram hashing embedder, fused via Reciprocal Rank Fusion (RRF).

## Consequences
- Runs 100% offline with zero external model weights in CI/Docker.
- Improved `Recall@3` from `86.98%` (BM25) and `84.38%` (Dense) to `91.15%` (Hybrid).
- Can be swapped for API embeddings (`OpenAI`/`Gemini`) without changing the retriever interface.

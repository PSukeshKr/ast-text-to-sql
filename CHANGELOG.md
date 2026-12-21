# Changelog

All notable changes to this project are documented in this file.
Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and [Semantic Versioning](https://semver.org/).

## [0.1.0] - 2026-12-21

### Added
- Hybrid BM25 + dense n-gram schema retriever (`src/ast_sql/retriever.py`) with RRF fusion.
- SQLGlot AST validator (`src/ast_sql/validator.py`) blocking DDL/DML, multi-statements, file functions, unauthorized tables, and clamping `LIMIT`.
- Hardened read-only DuckDB sandbox (`src/ast_sql/sandbox.py`) with `enable_external_access=false`, `lock_configuration=true`, memory/thread caps, and query timeouts.
- FastAPI service (`src/ast_sql/app.py`) with JSON structured logging, request IDs, `/health`, `/schema`, `/validate`, `/query`, and interactive demo UI.
- 48-query evaluation harness (`eval/run_eval.py`) measuring Retrieval `Recall@k`, multi-run Execution Accuracy, and Adversarial Block Rate.
- Multi-stage non-root `Dockerfile`, CI workflow, ADRs, and full `pytest` suite.

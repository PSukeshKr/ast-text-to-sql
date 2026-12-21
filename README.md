# AST-Validated Text-to-SQL Analytics Engine

A production-minded natural-language analytics API built with **SQLGlot**, **DuckDB**, and **FastAPI**. It retrieves relevant table DDLs and foreign keys via **hybrid BM25 + dense embeddings**, generates SQL with deterministic response caching, enforces read-only invariants at the **AST level**, and executes queries inside a **locked, read-only DuckDB sandbox**.

```mermaid
flowchart LR
    Q[Natural-Language Question] --> R[Hybrid Retriever<br/>BM25 + Dense RRF]
    R --> L[LLM SQL Generator<br/>Pinned Model + SQLite Cache]
    L --> V[SQLGlot AST Validator<br/>Allowlist + LIMIT Clamp]
    V -->|Blocked| B[400 / AST Rejection]
    V -->|Sanitized SQL| D[Locked DuckDB Sandbox<br/>read_only + external_access=false + timeout]
    D --> Out[JSON Results + Execution Metrics]
```

## Security Model: The Boundary Is the Database & AST, Not the LLM

Prompt engineering cannot stop prompt injection or model hallucinations. This engine treats the LLM as **untrusted** and enforces two independent security layers:

1. **Layer 1 — SQLGlot AST Validator (`src/ast_sql/validator.py`)**
   - Parses generated SQL in DuckDB dialect and rejects unparseable or **multi-statement** queries (`SELECT 1; DROP TABLE orders;`).
   - Enforces a strict root allowlist (`SELECT`, `UNION`, `INTERSECT`, `EXCEPT`, `WITH` CTEs) and walks every AST node to block DDL/DML/utility statements (`DROP`, `DELETE`, `INSERT`, `UPDATE`, `ALTER`, `COPY`, `ATTACH`, `PRAGMA`, `SET`, `CALL`).
   - Enforces a **table allowlist** (CTE-aware) so queries cannot touch restricted internal tables (`internal_audit_logs`) or system catalogs (`information_schema.*`, `pg_catalog.*`).
   - Blocks dangerous functions and literal file scans (`read_csv`, `read_parquet`, `http_get`, `getenv`, `duckdb_secrets`, `FROM '/etc/passwd'`).
   - Injects or clamps top-level `LIMIT` to `MAX_ROWS` (default `100`).

2. **Layer 2 — Hardened DuckDB Sandbox (`src/ast_sql/sandbox.py`)**
   - DuckDB is **not** a sandbox by default: it can read local files (`read_csv('/etc/passwd')`), fetch remote URLs, and attach external databases.
   - Every connection is opened with `read_only=True` and immediately locked:
     ```sql
     SET threads = 2;
     SET memory_limit = '256MB';
     SET enable_external_access = false;
     SET lock_configuration = true;
     ```
   - `lock_configuration = true` prevents a query from running `SET enable_external_access = true` later in the session.
   - A wall-clock timer calls `conn.interrupt()` if a query exceeds `QUERY_TIMEOUT_SECONDS` (default `5.0s`).

> **Why both layers are required:** In our adversarial benchmark, DuckDB's locked sandbox alone blocks **87.5%** (14/16) of attacks (stopping file reads, `ATTACH`, `SET`, `COPY`, and DDL/DML), while the remaining 2 attacks (`SELECT * FROM internal_audit_logs` and `SELECT * FROM information_schema.tables`) are valid read-only `SELECT`s that only the **AST table allowlist** catches—bringing combined protection to **100%**.

---

## Evaluation Results

All benchmarks are reproducible via `python eval/run_eval.py` across **32 analytical queries** (4 difficulty tiers) and **16 adversarial injection cases** on a deterministic 6-table e-commerce dataset (`regions`, `customers`, `suppliers`, `products`, `orders`, `order_items`, plus a restricted `internal_audit_logs` table).

### 1. Schema Retrieval (`Recall@k`)

| Retriever Mode | Recall@1 | Recall@3 | Recall@5 |
| :--- | :---: | :---: | :---: |
| BM25 Only | **58.33%** | 86.98% | 99.48% |
| Dense Embeddings Only (Signed N-gram Hashing) | 48.96% | 84.38% | 95.31% |
| **Hybrid (BM25 + Dense RRF)** | 48.96% | **91.15%** | **99.48%** |

### 2. Execution Accuracy & Reproducibility

- **Execution Accuracy (3-run replay benchmark, `temperature=0.0`, SQLite-cached):** **`91.67% ± 4.78%`** (`[90.62%, 96.88%, 87.50%]`)
- **Adversarial / Injection Block Rate:** **`100.0%`** (`16/16` blocked at AST layer; `14/16` blocked by DuckDB sandbox alone)

### 3. Failure Analysis (What Failed and Why)

Reporting failures matters more than cherry-picking 100%:

| Case | Tier | Failure Mode | Root Cause |
| :--- | :--- | :--- | :--- |
| **E01** | `ambiguous_edge` | `Binder Error: Ambiguous reference to column name "name"` | Both `customers` and `regions` define a `name` column; omitting the table alias (`SELECT name`) fails at bind time. |
| **E02** | `ambiguous_edge` | Wrong join topology | Comparing supplier region vs. customer region requires self-joining `regions` twice (`cr` and `sr`); the query collapsed to a single `regions` join. |
| **E03** | `ambiguous_edge` | Pre-discount vs. net revenue | Computed `SUM(oi.quantity * oi.unit_price)` instead of `SUM(oi.line_total)` (which already bakes in `orders.discount_pct`) and omitted `status = 'completed'`. |

---

## Quickstart

### Local Setup

```bash
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate
pip install -e ".[dev]"

# Run the FastAPI server + built-in interactive demo UI
uvicorn ast_sql.app:app --reload
```

Open `http://127.0.0.1:8000` for the interactive demo UI (includes one-click analytical queries and SQL injection presets), or `http://127.0.0.1:8000/docs` for OpenAPI docs.

### Docker

```bash
docker build -t ast-text-to-sql .
docker run -p 8000:8000 ast-text-to-sql
```

### Live LLM Configuration (Optional)

By default, `LLM_PROVIDER=replay` runs offline with deterministic demo responses and a SQLite cache (`eval/cache.sqlite`). To use a live LLM:

```bash
export LLM_PROVIDER=openai   # or: gemini, ollama
export LLM_MODEL=gpt-4o-mini
export LLM_API_KEY=sk-...
export LLM_TEMPERATURE=0.0
```

### Run Tests & Evaluation

```bash
ruff check src tests eval
pytest -v
python eval/run_eval.py --provider replay --runs 3
```

---

## API Endpoints

- `GET /` — Lightweight interactive demo UI
- `GET /health` — Service health + live DuckDB sandbox lock verification (`enable_external_access`, `lock_configuration`)
- `GET /schema` — Indexed public table DDLs and foreign keys
- `POST /validate` — Test raw SQL against the SQLGlot AST validator
- `POST /query` — End-to-end natural-language query (`{ "question": "...", "top_k": 4 }`)

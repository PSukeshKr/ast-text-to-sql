# Stage 1: Build wheel & pre-populate deterministic DuckDB database
FROM python:3.12.8-slim-bookworm AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /build

COPY pyproject.toml requirements.lock ./
COPY src ./src

RUN pip install --upgrade pip==25.0.1 && \
    pip install --prefix=/install -r requirements.lock && \
    pip install --prefix=/install --no-deps .

# Stage 2: Minimal non-root runtime
FROM python:3.12.8-slim-bookworm AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/usr/local/bin:$PATH"

RUN useradd --create-home --shell /bin/bash appuser
WORKDIR /app

COPY --from=builder /install /usr/local
COPY --chown=appuser:appuser src ./src
COPY --chown=appuser:appuser eval ./eval

RUN mkdir -p /app/data && \
    python -c "from ast_sql.dataset import build_database; build_database('/app/data/analytics.duckdb', overwrite=True)" && \
    chown -R appuser:appuser /app

USER appuser
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health').read()" || exit 1

CMD ["uvicorn", "ast_sql.app:app", "--host", "0.0.0.0", "--port", "8000"]

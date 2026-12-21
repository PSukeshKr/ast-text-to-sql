FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY pyproject.toml ./
COPY src ./src
COPY eval ./eval

RUN pip install --upgrade pip && pip install .

# Pre-build the deterministic DuckDB analytics database at image build time
RUN python -c "from ast_sql.dataset import build_database; build_database('data/analytics.duckdb', overwrite=True)"

EXPOSE 8000

CMD ["uvicorn", "ast_sql.app:app", "--host", "0.0.0.0", "--port", "8000"]

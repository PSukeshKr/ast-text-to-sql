"""Application configuration via environment variables."""

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # LLM settings
    llm_provider: str = "replay"  # "openai", "gemini", "ollama", or "replay"
    llm_model: str = "gpt-4o-mini"
    llm_temperature: float = 0.0
    llm_api_key: str = ""
    llm_base_url: str = ""

    # Sandbox & guardrails
    max_rows: int = 100
    query_timeout_seconds: float = 5.0
    db_path: str = "data/analytics.duckdb"
    cache_path: str = "eval/cache.sqlite"

    # Retrieval
    retrieval_top_k: int = 4
    bm25_weight: float = 0.5
    dense_weight: float = 0.5

    @property
    def db_file(self) -> Path:
        return Path(self.db_path)

    @property
    def cache_file(self) -> Path:
        return Path(self.cache_path)


settings = Settings()

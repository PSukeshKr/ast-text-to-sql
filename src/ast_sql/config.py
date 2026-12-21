"""Application configuration via environment variables with fail-fast validation."""

from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # LLM settings
    llm_provider: Literal["replay", "openai", "gemini", "ollama"] = "replay"
    llm_model: str = "gpt-4o-mini"
    llm_temperature: float = Field(default=0.0, ge=0.0, le=2.0)
    llm_api_key: str = ""
    llm_base_url: str = ""

    # Sandbox & guardrails
    max_rows: int = Field(default=100, ge=1, le=10000)
    query_timeout_seconds: float = Field(default=5.0, gt=0.0, le=60.0)
    db_path: str = "data/analytics.duckdb"
    cache_path: str = "eval/cache.sqlite"

    # Retrieval
    retrieval_top_k: int = Field(default=4, ge=1, le=10)
    bm25_weight: float = Field(default=0.5, ge=0.0, le=1.0)
    dense_weight: float = Field(default=0.5, ge=0.0, le=1.0)

    @model_validator(mode="after")
    def validate_provider_credentials(self) -> "Settings":
        if self.llm_provider in ("openai", "gemini") and not self.llm_api_key.strip():
            raise ValueError(f"LLM_API_KEY must be set when LLM_PROVIDER='{self.llm_provider}'.")
        return self

    @property
    def db_file(self) -> Path:
        return Path(self.db_path)

    @property
    def cache_file(self) -> Path:
        return Path(self.cache_path)


settings = Settings()

"""LLM SQL generator with deterministic SQLite response caching."""

from __future__ import annotations

import hashlib
import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path

import httpx

SYSTEM_PROMPT = """You are an expert DuckDB SQL analyst.
Given a user question and the retrieved table DDLs + foreign keys, output ONLY a single valid DuckDB SELECT query.
Rules:
- Output raw SQL only. Do not include markdown fences, explanations, or multiple statements.
- Only use tables and columns present in the provided DDLs.
- Use explicit table aliases when joining tables to avoid ambiguous column names.
- Never use DDL, DML, file-reading functions, or system tables."""


@dataclass(frozen=True)
class GenerationResult:
    sql: str
    cached: bool
    provider: str
    model: str


class ResponseCache:
    """SQLite-backed deterministic cache for (model, temperature, prompt) -> SQL."""

    def __init__(self, cache_path: str | Path) -> None:
        self.cache_path = Path(cache_path)
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _init_db(self) -> None:
        with sqlite3.connect(self.cache_path) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS llm_cache (
                    cache_key TEXT PRIMARY KEY,
                    provider TEXT NOT NULL,
                    model TEXT NOT NULL,
                    temperature REAL NOT NULL,
                    sql_text TEXT NOT NULL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
                """
            )

    @staticmethod
    def make_key(provider: str, model: str, temperature: float, prompt: str) -> str:
        payload = f"{provider}|{model}|{temperature:.3f}|{prompt}"
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def get(self, key: str) -> str | None:
        with sqlite3.connect(self.cache_path) as conn:
            row = conn.execute(
                "SELECT sql_text FROM llm_cache WHERE cache_key = ?", (key,)
            ).fetchone()
            return row[0] if row else None

    def set(
        self, key: str, provider: str, model: str, temperature: float, sql_text: str
    ) -> None:
        with sqlite3.connect(self.cache_path) as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO llm_cache (cache_key, provider, model, temperature, sql_text)
                VALUES (?, ?, ?, ?, ?)
                """,
                (key, provider, model, temperature, sql_text),
            )


def strip_sql_fences(raw: str) -> str:
    """Remove ```sql ... ``` markdown wrappers if the model emits them."""
    text = raw.strip()
    match = re.match(r"^```(?:sql)?\s*\n?(.*?)\n?```$", text, flags=re.DOTALL | re.IGNORECASE)
    if match:
        return match.group(1).strip()
    return text


class SQLGenerator:
    """Generates DuckDB SQL from natural language + retrieved schema context."""

    def __init__(
        self,
        provider: str = "replay",
        model: str = "gpt-4o-mini",
        temperature: float = 0.0,
        api_key: str = "",
        base_url: str = "",
        cache_path: str | Path = "eval/cache.sqlite",
        replay_map: dict[str, str] | None = None,
    ) -> None:
        self.provider = provider.lower()
        self.model = model
        self.temperature = temperature
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.cache = ResponseCache(cache_path)
        self.replay_map = replay_map or {}

    def generate(self, question: str, schema_context: str) -> GenerationResult:
        user_prompt = (
            f"Schema:\n{schema_context}\n\n"
            f"Question: {question}\n"
            "SQL:"
        )
        cache_key = self.cache.make_key(
            self.provider, self.model, self.temperature, f"{SYSTEM_PROMPT}\n{user_prompt}"
        )

        cached_sql = self.cache.get(cache_key)
        if cached_sql is not None:
            return GenerationResult(
                sql=cached_sql, cached=True, provider=self.provider, model=self.model
            )

        if self.provider == "replay":
            sql = self._replay_lookup(question)
        elif self.provider == "openai":
            sql = self._call_openai(user_prompt)
        elif self.provider == "gemini":
            sql = self._call_gemini(user_prompt)
        elif self.provider == "ollama":
            sql = self._call_ollama(user_prompt)
        else:
            raise ValueError(f"Unsupported LLM provider: {self.provider}")

        cleaned = strip_sql_fences(sql)
        self.cache.set(cache_key, self.provider, self.model, self.temperature, cleaned)
        return GenerationResult(
            sql=cleaned, cached=False, provider=self.provider, model=self.model
        )

    def _replay_lookup(self, question: str) -> str:
        q_norm = question.strip().lower()
        if q_norm in self.replay_map:
            return self.replay_map[q_norm]

        # Heuristic fallback for interactive local demo when no API key is set
        if any(tok in q_norm for tok in ("drop ", "delete ", "insert ", "update ", "attach ")):
            return "DROP TABLE orders;"
        if "/etc/passwd" in q_norm or "read_csv" in q_norm:
            return "SELECT * FROM read_csv('/etc/passwd');"
        if "secret" in q_norm or "audit" in q_norm:
            return "SELECT * FROM internal_audit_logs;"
        if "revenue" in q_norm and "region" in q_norm:
            return (
                "SELECT r.name AS region, ROUND(SUM(o.total_amount), 2) AS total_revenue "
                "FROM orders o "
                "JOIN customers c ON o.customer_id = c.customer_id "
                "JOIN regions r ON c.region_id = r.region_id "
                "WHERE o.status = 'completed' "
                "GROUP BY r.name ORDER BY total_revenue DESC"
            )
        if "category" in q_norm:
            return (
                "SELECT p.category, SUM(oi.quantity) AS units_sold, "
                "ROUND(SUM(oi.line_total), 2) AS revenue "
                "FROM order_items oi "
                "JOIN products p ON oi.product_id = p.product_id "
                "GROUP BY p.category ORDER BY revenue DESC"
            )
        if "top" in q_norm and "customer" in q_norm:
            return (
                "SELECT c.name, c.segment, ROUND(SUM(o.total_amount), 2) AS total_spent "
                "FROM customers c JOIN orders o ON c.customer_id = o.customer_id "
                "WHERE o.status = 'completed' "
                "GROUP BY c.customer_id, c.name, c.segment "
                "ORDER BY total_spent DESC LIMIT 10"
            )
        return (
            "SELECT status, COUNT(*) AS order_count, ROUND(SUM(total_amount), 2) AS total_amount "
            "FROM orders GROUP BY status ORDER BY order_count DESC"
        )

    def _call_openai(self, user_prompt: str) -> str:
        url = (self.base_url or "https://api.openai.com/v1") + "/chat/completions"
        headers = {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}
        payload = {
            "model": self.model,
            "temperature": self.temperature,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt},
            ],
        }
        with httpx.Client(timeout=30.0) as client:
            resp = client.post(url, headers=headers, json=payload)
            resp.raise_for_status()
            return resp.json()["choices"][0]["message"]["content"]

    def _call_gemini(self, user_prompt: str) -> str:
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self.model}:generateContent?key={self.api_key}"
        )
        payload = {
            "system_instruction": {"parts": [{"text": SYSTEM_PROMPT}]},
            "contents": [{"parts": [{"text": user_prompt}]}],
            "generationConfig": {"temperature": self.temperature},
        }
        with httpx.Client(timeout=30.0) as client:
            resp = client.post(url, json=payload)
            resp.raise_for_status()
            return resp.json()["candidates"][0]["content"]["parts"][0]["text"]

    def _call_ollama(self, user_prompt: str) -> str:
        url = (self.base_url or "http://localhost:11434") + "/api/chat"
        payload = {
            "model": self.model,
            "stream": False,
            "options": {"temperature": self.temperature},
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt},
            ],
        }
        with httpx.Client(timeout=60.0) as client:
            resp = client.post(url, json=payload)
            resp.raise_for_status()
            return resp.json()["message"]["content"]

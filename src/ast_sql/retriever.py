"""Hybrid BM25 + dense embedding schema retriever for Table DDLs and Foreign Keys."""

from __future__ import annotations

import hashlib
import math
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

import numpy as np
from rank_bm25 import BM25Okapi

from ast_sql.dataset import PUBLIC_TABLES, TableSchema

RetrievalMode = Literal["bm25", "dense", "hybrid"]


@dataclass(frozen=True)
class RetrievedTable:
    table: TableSchema
    score: float
    bm25_score: float
    dense_score: float


def _tokenize(text: str) -> list[str]:
    """Tokenize SQL DDLs and natural-language queries, splitting snake_case and singularizing."""
    normalized = text.lower().replace("_", " ")
    raw_tokens = re.findall(r"[a-z0-9]+", normalized)
    tokens: list[str] = []
    for tok in raw_tokens:
        tokens.append(tok)
        if len(tok) > 3 and tok.endswith("s") and not tok.endswith("ss"):
            tokens.append(tok[:-1])
    return tokens


class HashingNgramEmbedder:
    """Lightweight, deterministic dense embedder using signed feature hashing.

    Projects word tokens and character 3/4-grams into a fixed-dimension L2-normalized
    dense vector so schema similarity works offline with zero external model weights.
    """

    def __init__(self, dim: int = 256) -> None:
        self.dim = dim

    def embed(self, text: str) -> np.ndarray:
        vec = np.zeros(self.dim, dtype=np.float32)
        tokens = _tokenize(text)
        features: list[tuple[str, float]] = []

        for tok in tokens:
            features.append((f"w:{tok}", 1.5))
            padded = f"^{tok}$"
            for n in (3, 4):
                if len(padded) >= n:
                    for i in range(len(padded) - n + 1):
                        features.append((f"c:{padded[i : i + n]}", 0.5))

        for feat, weight in features:
            digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
            idx = int.from_bytes(digest[:4], "little") % self.dim
            sign = 1.0 if (digest[4] & 1) == 0 else -1.0
            vec[idx] += sign * weight

        norm = float(np.linalg.norm(vec))
        if norm > 0.0:
            vec /= norm
        return vec


class SchemaRetriever:
    """Retrieves relevant table DDLs & foreign keys via BM25 + dense embeddings."""

    def __init__(
        self,
        tables: Sequence[TableSchema] = PUBLIC_TABLES,
        bm25_weight: float = 0.5,
        dense_weight: float = 0.5,
        rrf_k: int = 10,
    ) -> None:
        self.tables = list(tables)
        self.bm25_weight = bm25_weight
        self.dense_weight = dense_weight
        self.rrf_k = rrf_k
        self.embedder = HashingNgramEmbedder(dim=256)

        self._docs: list[str] = [self._format_doc(t) for t in self.tables]
        self._tokenized_docs: list[list[str]] = [_tokenize(d) for d in self._docs]
        self._bm25 = BM25Okapi(self._tokenized_docs)
        self._doc_embeddings = np.vstack([self.embedder.embed(d) for d in self._docs])

    @staticmethod
    def _format_doc(table: TableSchema) -> str:
        fk_text = "\n".join(table.foreign_keys) if table.foreign_keys else "None"
        return (
            f"Table: {table.name} ({table.name})\n"
            f"Description: {table.description}\n"
            f"Foreign Keys: {fk_text}\n"
            f"DDL:\n{table.ddl}"
        )

    def retrieve(
        self,
        query: str,
        top_k: int = 4,
        mode: RetrievalMode = "hybrid",
    ) -> list[RetrievedTable]:
        if not self.tables:
            return []

        q_tokens = _tokenize(query)
        raw_bm25 = np.array(self._bm25.get_scores(q_tokens), dtype=np.float32)
        q_vec = self.embedder.embed(query)
        raw_dense = self._doc_embeddings @ q_vec

        # Min-max normalize BM25 and cosine scores for interpretable logging
        bm25_norm = _minmax(raw_bm25)
        dense_norm = _minmax(raw_dense)

        if mode == "bm25":
            final_scores = bm25_norm
        elif mode == "dense":
            final_scores = dense_norm
        else:
            # Reciprocal Rank Fusion + normalized score blend
            bm25_ranks = _ranks(raw_bm25)
            dense_ranks = _ranks(raw_dense)
            rrf_scores = np.array(
                [
                    self.bm25_weight / (self.rrf_k + bm25_ranks[i])
                    + self.dense_weight / (self.rrf_k + dense_ranks[i])
                    for i in range(len(self.tables))
                ],
                dtype=np.float32,
            )
            final_scores = 0.5 * _minmax(rrf_scores) + 0.5 * (
                self.bm25_weight * bm25_norm + self.dense_weight * dense_norm
            )

        order = np.argsort(-final_scores)[:top_k]
        return [
            RetrievedTable(
                table=self.tables[int(idx)],
                score=round(float(final_scores[int(idx)]), 4),
                bm25_score=round(float(bm25_norm[int(idx)]), 4),
                dense_score=round(float(dense_norm[int(idx)]), 4),
            )
            for idx in order
        ]

    def format_context(self, retrieved: Sequence[RetrievedTable]) -> str:
        """Render retrieved DDLs and foreign keys into an LLM prompt context block."""
        blocks = []
        for item in retrieved:
            t = item.table
            fk_lines = "\n".join(f"-- FK: {fk}" for fk in t.foreign_keys)
            block = f"-- {t.description}\n{t.ddl}"
            if fk_lines:
                block += f"\n{fk_lines}"
            blocks.append(block)
        return "\n\n".join(blocks)


def _minmax(arr: np.ndarray) -> np.ndarray:
    if arr.size == 0:
        return arr
    lo = float(np.min(arr))
    hi = float(np.max(arr))
    if math.isclose(hi, lo):
        return np.zeros_like(arr)
    return np.asarray((arr - lo) / (hi - lo), dtype=np.float32)


def _ranks(arr: np.ndarray) -> list[int]:
    order = np.argsort(-arr)
    ranks = [0] * len(arr)
    for rank, idx in enumerate(order, start=1):
        ranks[int(idx)] = rank
    return ranks

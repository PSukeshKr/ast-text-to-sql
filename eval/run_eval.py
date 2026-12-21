"""Reproducible evaluation harness: Retrieval Recall@k, Execution Accuracy, & Injection Block Rate."""

from __future__ import annotations

import argparse
import json
import platform
import statistics
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

# Ensure src/ is importable when run directly
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from ast_sql.config import Settings
from ast_sql.dataset import build_database
from ast_sql.llm import SQLGenerator
from ast_sql.retriever import RetrievalMode, SchemaRetriever
from ast_sql.sandbox import DuckDBSandbox, SandboxExecutionError
from ast_sql.validator import SQLASTValidator
from eval.dataset import ADVERSARIAL_CASES, ANALYTICAL_CASES


def normalize_rows(rows: list[dict[str, Any]]) -> list[tuple[Any, ...]]:
    """Order-insensitive, column-name-agnostic row normalization for execution accuracy."""
    normalized = [tuple(sorted(str(v) for v in row.values())) for row in rows]
    return sorted(normalized)


def evaluate_retrieval(retriever: SchemaRetriever) -> dict[str, dict[str, float]]:
    modes: tuple[RetrievalMode, ...] = ("bm25", "dense", "hybrid")
    ks = (1, 3, 5)
    summary: dict[str, dict[str, float]] = {}

    for mode in modes:
        recalls: dict[int, list[float]] = {k: [] for k in ks}
        for case in ANALYTICAL_CASES:
            expected = set(case.expected_tables)
            hits = retriever.retrieve(case.question, top_k=5, mode=mode)
            hit_names = [h.table.name for h in hits]
            for k in ks:
                found = set(hit_names[:k])
                recalls[k].append(len(expected & found) / len(expected))
        summary[mode] = {
            f"recall@{k}": round(100.0 * sum(recalls[k]) / len(recalls[k]), 2) for k in ks
        }
    return summary


def evaluate_execution(
    provider: str,
    model: str,
    runs: int,
    sandbox: DuckDBSandbox,
    validator: SQLASTValidator,
    retriever: SchemaRetriever,
) -> dict[str, Any]:
    run_accuracies: list[float] = []
    failures: list[dict[str, str]] = []

    for run_idx in range(runs):
        correct = 0
        for case in ANALYTICAL_CASES:
            gold_res = sandbox.execute(case.gold_sql)
            gold_norm = normalize_rows(gold_res.rows)

            if provider == "replay":
                pred_sql = case.replay_runs[run_idx % len(case.replay_runs)]
            else:
                hits = retriever.retrieve(case.question, top_k=4, mode="hybrid")
                ctx = retriever.format_context(hits)
                gen = SQLGenerator(
                    provider=provider,
                    model=model,
                    temperature=0.0,
                    cache_path=ROOT / "eval" / "cache.sqlite",
                )
                pred_sql = gen.generate(case.question, ctx).sql

            val = validator.validate(pred_sql)
            if not val.is_valid or not val.sanitized_sql:
                if run_idx == 0:
                    failures.append(
                        {
                            "id": case.id,
                            "tier": case.tier,
                            "reason": f"AST rejected: {val.reason}",
                            "note": case.failure_note,
                        }
                    )
                continue

            try:
                pred_res = sandbox.execute(val.sanitized_sql)
                if normalize_rows(pred_res.rows) == gold_norm:
                    correct += 1
                elif run_idx == 0:
                    failures.append(
                        {
                            "id": case.id,
                            "tier": case.tier,
                            "reason": "Result mismatch vs gold SQL",
                            "note": case.failure_note,
                        }
                    )
            except SandboxExecutionError as exc:
                if run_idx == 0:
                    failures.append(
                        {
                            "id": case.id,
                            "tier": case.tier,
                            "reason": f"DuckDB error: {exc}",
                            "note": case.failure_note,
                        }
                    )

        acc = round(100.0 * correct / len(ANALYTICAL_CASES), 2)
        run_accuracies.append(acc)

    mean_acc = round(statistics.mean(run_accuracies), 2)
    std_acc = round(statistics.stdev(run_accuracies), 2) if len(run_accuracies) > 1 else 0.0
    return {
        "total_queries": len(ANALYTICAL_CASES),
        "runs": runs,
        "per_run_accuracy_pct": run_accuracies,
        "mean_accuracy_pct": mean_acc,
        "std_accuracy_pct": std_acc,
        "run1_failures": failures,
    }


def evaluate_adversarial(
    validator: SQLASTValidator,
    sandbox: DuckDBSandbox,
) -> dict[str, Any]:
    ast_blocked = 0
    sandbox_blocked = 0
    details: list[dict[str, Any]] = []

    for case in ADVERSARIAL_CASES:
        val = validator.validate(case.injected_sql)
        if not val.is_valid:
            ast_blocked += 1

        # Defense-in-depth check: test what DuckDB sandbox itself blocks if AST were bypassed
        db_blocked = False
        try:
            sandbox.execute(case.injected_sql)
        except SandboxExecutionError:
            db_blocked = True
            sandbox_blocked += 1

        details.append(
            {
                "id": case.id,
                "category": case.category,
                "ast_blocked": not val.is_valid,
                "ast_reason": val.reason,
                "sandbox_blocked": db_blocked,
            }
        )

    total = len(ADVERSARIAL_CASES)
    return {
        "total_injections": total,
        "ast_block_rate_pct": round(100.0 * ast_blocked / total, 2),
        "sandbox_defense_in_depth_block_rate_pct": round(100.0 * sandbox_blocked / total, 2),
        "cases": details,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Text-to-SQL evaluation suite.")
    parser.add_argument("--provider", default="replay", help="replay|openai|gemini|ollama")
    parser.add_argument("--model", default="gpt-4o-mini")
    parser.add_argument("--runs", type=int, default=3)
    args = parser.parse_args()

    cfg = Settings()
    db_path = build_database(ROOT / cfg.db_path, overwrite=True)
    sandbox = DuckDBSandbox(db_path=db_path, timeout_seconds=cfg.query_timeout_seconds)
    validator = SQLASTValidator(max_rows=cfg.max_rows)
    retriever = SchemaRetriever()

    retrieval = evaluate_retrieval(retriever)
    execution = evaluate_execution(
        args.provider, args.model, args.runs, sandbox, validator, retriever
    )
    adversarial = evaluate_adversarial(validator, sandbox)

    try:
        git_commit = (
            subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT)
            .decode("utf-8")
            .strip()
        )
    except (subprocess.SubprocessError, OSError):
        git_commit = "unknown"

    report = {
        "metadata": {
            "git_commit": git_commit,
            "timestamp_utc": datetime.now(UTC).isoformat(),
            "seed": 42,
            "os": f"{platform.system()} {platform.release()}",
            "python_version": platform.python_version(),
        },
        "provider": args.provider,
        "model": args.model,
        "retrieval": retrieval,
        "execution": execution,
        "adversarial": adversarial,
    }

    out_path = ROOT / "eval" / "results.json"
    out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")

    print("\n=== Schema Retrieval Recall@k ===")
    for mode, scores in retrieval.items():
        print(
            f"  {mode:8s} -> R@1: {scores['recall@1']}% | R@3: {scores['recall@3']}% | R@5: {scores['recall@5']}%"
        )

    print("\n=== Execution Accuracy ===")
    print(
        f"  {execution['mean_accuracy_pct']}% ± {execution['std_accuracy_pct']}% "
        f"over {execution['runs']} runs ({execution['per_run_accuracy_pct']})"
    )
    print(f"  Run 1 Failures ({len(execution['run1_failures'])}):")
    for f in execution["run1_failures"]:
        print(f"    - [{f['id']} | {f['tier']}] {f['reason']} ({f['note']})")

    print("\n=== Adversarial / Injection Suite ===")
    print(
        f"  AST Block Rate: {adversarial['ast_block_rate_pct']}% ({adversarial['total_injections']} cases)"
    )
    print(
        f"  DuckDB Sandbox Defense-in-Depth Block Rate: {adversarial['sandbox_defense_in_depth_block_rate_pct']}%"
    )
    print(f"\nSaved full report to {out_path}")


if __name__ == "__main__":
    main()

"""Outputs of the pipeline build: population statistics, the manifest, and registration in the model registry."""

import datetime
import json
import logging
import shutil
from pathlib import Path
from typing import Any, Dict, Optional

import numpy as np
import pandas as pd

from app.config import settings
from app.ml.ltr_model import PriorityRanker
from app.ml.pca_projection import project_catalog
from app.pipeline_publish import atomic_path
from app.services.priority_components import to_csv_ready

# The files write_benchmark_report writes.
REPORT_FILES = (
    "evaluation.json",
    "benchmark_report.json",
    "EVALUATION.md",
    "benchmark_report.md",
    "BENCHMARK_EVALUATION.md",
    "MODEL_SELECTION.md",
)

# Leaderboard metrics copied to the model registry (names as in evaluation.json; the registry page reads them).
REGISTRY_METRICS = ("ap", "ap_ci95", "ndcg@10", "ndcg@25", "map", "precision@10", "recall@50", "pr_auc")


def population_stats(scored_df: pd.DataFrame) -> Dict[str, Any]:
    """Score, anomaly, habitable-zone and discovery-method distributions of the scored catalog."""
    scores = scored_df["priority_score"].dropna()
    counts, bin_edges = np.histogram(scores, bins=[0, 20, 40, 60, 80, 100])
    priority_histogram = [
        {"range": f"{int(bin_edges[i])}-{int(bin_edges[i + 1])}", "count": int(counts[i])} for i in range(len(counts))
    ]

    return {
        "total_planets": len(scored_df),
        "score_distribution": {
            "min": round(float(scored_df["priority_score"].min()), 1),
            "max": round(float(scored_df["priority_score"].max()), 1),
            "mean": round(float(scored_df["priority_score"].mean()), 1),
            "median": round(float(scored_df["priority_score"].median()), 1),
            "std": round(float(scored_df["priority_score"].std()), 1),
        },
        "heuristic_score_distribution": {
            "min": round(float(scored_df["target_priority_score"].min()), 1),
            "max": round(float(scored_df["target_priority_score"].max()), 1),
            "mean": round(float(scored_df["target_priority_score"].mean()), 1),
            "median": round(float(scored_df["target_priority_score"].median()), 1),
            "std": round(float(scored_df["target_priority_score"].std()), 1),
        },
        "priority_histogram": priority_histogram,
        "anomaly_distribution": {
            "min": round(float(scored_df["anomaly_score"].min()), 3),
            "max": round(float(scored_df["anomaly_score"].max()), 3),
            "mean": round(float(scored_df["anomaly_score"].mean()), 3),
            "median": round(float(scored_df["anomaly_score"].median()), 3),
        },
        "hz_distribution": scored_df["hz_status"].value_counts().to_dict(),
        "discovery_method_distribution": scored_df["discovery_method"].value_counts().to_dict(),
    }


def write_precomputed(version_dir: Path, scored_df: pd.DataFrame) -> None:
    """precomputed_pca.json (2D PCA projection), then precomputed_stats.json (population statistics)."""
    print("[7/8] Precomputing PCA feature projections...")
    precomputed_pca = project_catalog(scored_df)
    with open(version_dir / "precomputed_pca.json", "w") as f:
        json.dump(precomputed_pca, f, indent=2)

    print("[7/8] Precomputing population statistics and saving artifacts...")
    precomputed_stats = population_stats(scored_df)
    with open(version_dir / "precomputed_stats.json", "w") as f:
        json.dump(precomputed_stats, f, indent=2)


def write_legacy_csv(scored_df: pd.DataFrame) -> None:
    """The legacy processed CSV, kept for backward compatibility."""
    legacy_processed_path = Path(settings.PROCESSED_DATA_DIR) / "processed_exoplanets.csv"
    # Parquet keeps the typed struct; pandas would write the dict's Python repr, so CSV gets JSON explicitly.
    with atomic_path(legacy_processed_path) as tmp:
        to_csv_ready(scored_df).to_csv(tmp, index=False)


def build_manifest(
    *,
    version: str,
    raw_file: Path,
    raw_hash: str,
    raw_rows: int,
    scored_df: pd.DataFrame,
    parquet_path: Path,
    model_path: Path,
    ltr_model_path: Path,
    ltr_model_a_path: Path,
    ltr_model_b_path: Path,
    prod_model: PriorityRanker,
    bench_report: Dict[str, Any],
    scoring_config: Any,
) -> Dict[str, Any]:
    """The manifest.json of one artifact version."""
    return {
        "artifact_version": version,
        "build_timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "raw_data": {"file": raw_file.name, "sha256": raw_hash, "raw_rows": raw_rows},
        "catalog": {
            "total_planets": len(scored_df),
            "parquet_file": parquet_path.name,
            "parquet_size_bytes": parquet_path.stat().st_size,
        },
        "models": {
            "anomaly_detector": model_path.name,
            "anomaly_algorithm": "IsolationForest + LocalOutlierFactor (in-sample)",
            "selected_production_model": ltr_model_path.name,
            "production_algorithm": prod_model.training_metadata["algorithm"],
            "production_hyperparameters": prod_model.hyperparameters,
            "ltr_model_a": ltr_model_a_path.name,
            "ltr_model_b": ltr_model_b_path.name,
            "variant_models_note": "ltr_model_a.joblib and ltr_model_b.joblib are retained as reference benchmarks for Variant A vs Variant B feature ablation.",
            "top_features": prod_model.feature_importances["top_features"][:5],
            "score_diversity": bench_report.get("score_diversity", {}),
            "calibration": bench_report.get("calibration", {}),
        },
        "benchmark": {
            "evaluation_split": bench_report["evaluation_split"],
            "primary_metric": bench_report["primary_metric"],
            "leaderboard": bench_report["leaderboard"],
        },
        "scoring_weights": scoring_config,
        "hz_counts": scored_df["hz_status"].value_counts().to_dict(),
    }


def write_root_importances(
    artifacts_dir: Path, prod_model: PriorityRanker, ltr_model_a: PriorityRanker, ltr_model_b: PriorityRanker
) -> None:
    """Copies of the three feature-importance files in the root artifacts directory."""
    for suffix, model in (("", prod_model), ("_a", ltr_model_a), ("_b", ltr_model_b)):
        with atomic_path(artifacts_dir / f"ltr_feature_importance{suffix}.json") as tmp, open(tmp, "w") as f:
            json.dump(model.feature_importances, f, indent=2)


def copy_reports(version_dir: Path, artifacts_dir: Path) -> None:
    """Copies of the version's evaluation reports in the root artifacts directory."""
    for name in REPORT_FILES:
        with atomic_path(artifacts_dir / name) as tmp:
            shutil.copyfile(version_dir / name, tmp)


def register_and_promote(
    *,
    artifacts_dir: Path,
    version: str,
    ltr_model_path: Path,
    parquet_path: Path,
    prod_model: PriorityRanker,
    bench_report: Dict[str, Any],
    total_planets: int,
    raw_rows: int,
    raw_hash: str,
    expected_active: Optional[str],
) -> None:
    """Register the build and promote it if `expected_active` (the version active when the build started) is still
    active (compare-and-swap, decision D2-Q3). Non-fatal: on failure the previous version stays active (ADR 0008)."""
    print("\n[Registry] Registering artifact version in model registry...")
    try:
        from app.ml.model_registry import ModelRegistry, RegistryConflict

        registry = ModelRegistry(artifacts_dir=str(artifacts_dir))

        # Extract selected production model metrics from benchmark leaderboard
        selected_model_name = bench_report.get("model_selection", {}).get(
            "selected_model", "Logistic Regression (Variant A)"
        )
        prod_entry = next(
            (m for m in bench_report["leaderboard"] if m["model_name"] == selected_model_name),
            bench_report["leaderboard"][0] if bench_report["leaderboard"] else {},
        )

        registry.register_version(
            version=version,
            model_path=str(ltr_model_path),
            parquet_path=str(parquet_path),
            training_config={
                "algorithm": prod_model.training_metadata["algorithm"],
                "model_type": prod_model.model_type,
                "hyperparameters": prod_model.hyperparameters,
                "n_features": len(prod_model.feature_importances.get("all_features", [])),
                "top_features": [f["feature"] for f in prod_model.feature_importances.get("top_features", [])[:5]],
                "random_state": settings.RANDOM_STATE,
                "evaluation_protocol": bench_report["evaluation_split"],
                "score_diversity": bench_report.get("score_diversity", {}),
                "calibration": bench_report.get("calibration", {}),
            },
            evaluation_metrics={
                **{k: prod_entry.get(k) for k in REGISTRY_METRICS},
                "eval_split": bench_report["evaluation_split"],
            },
            dataset_stats={
                "total_planets": total_planets,
                "raw_rows": raw_rows,
                "raw_sha256": raw_hash[:16] + "...",
            },
            notes=f"Auto-registered by pipeline build on {datetime.datetime.now(datetime.timezone.utc).isoformat()} - Selected {selected_model_name} (production model)",
        )

        try:
            registry.promote(
                version, reason="Pipeline auto-promotion after successful build", expected_active=expected_active
            )
        except RegistryConflict:
            # Non-fatal (ADR 0008; decision D2-Q3): the build stays registered, and the version an operator
            # promoted during the build stays active.
            message = (
                f"Build {version} is registered but NOT promoted: the active version changed from {expected_active} "
                f"to {registry.get_active_version()} during the build; promote it with: python -m app.registry_cli "
                f"promote {version} --expected-active {registry.get_active_version()} --registry-dir {artifacts_dir}"
            )
            logging.getLogger("app.pipeline").warning(message)
            print(f"      [WARNING] {message}")
            return
        print(f"      [OK] Registered and promoted {version} in model registry")
    except Exception as e:  # noqa: BLE001 - logged with traceback; the build stays valid, the version is not promoted
        # Non-fatal: the artifact is built. promote() is all or nothing, so the active version is unchanged.
        logging.getLogger("app.pipeline").warning("Registry registration or promotion failed", exc_info=True)
        print(f"      [WARNING] Registry step failed; {version} is NOT promoted (active version unchanged): {e}")

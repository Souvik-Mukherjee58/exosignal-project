"""Offline data and ML artifact build pipeline for ExoSignal.

Usage:
    python -m app.pipeline build [--version VERSION] [--raw-path PATH]
    python -m app.pipeline inspect [--version VERSION]
"""

import argparse
import datetime
import json
import logging
from pathlib import Path
from typing import Optional

import numpy as np
import pandas as pd

from app.config import settings
from app.integrity import sha256_file
from app.ml.anomaly_detection import AnomalyDetector
from app.ml.evaluation import RankingBenchmarkSuite
from app.ml.ground_truth import generate_ground_truth_labels
from app.ml.ltr_model import PriorityRanker
from app.ml.pca_projection import project_catalog
from app.scoring.priority_scorer import TargetPriorityScorer
from app.services.data_cleaning import DataCleaning
from app.services.feature_engineering import FeatureEngineering
from app.services.priority_components import to_csv_ready

ARTIFACTS_ROOT = Path("artifacts")

# Leaderboard metrics copied to the model registry (names as in evaluation.json; the registry page reads them).
REGISTRY_METRICS = ("ap", "ap_ci95", "ndcg@10", "ndcg@25", "map", "precision@10", "recall@50", "pr_auc")


def compute_sha256(filepath: Path) -> str:
    """Compute SHA256 hash of a file (the shared app.integrity.sha256_file)."""
    return sha256_file(filepath)


def build_artifacts(
    version: Optional[str] = None, raw_path: Optional[str] = None, artifacts_dir: Optional[Path] = None
) -> Path:
    """
    Execute offline build pipeline to generate immutable versioned artifacts:
    - planets.parquet
    - model.joblib
    - precomputed_pca.json
    - precomputed_stats.json
    - manifest.json
    """
    artifacts_dir = artifacts_dir or ARTIFACTS_ROOT
    artifacts_dir.mkdir(parents=True, exist_ok=True)

    # 1. Determine artifact version tag
    if not version:
        today_str = datetime.date.today().strftime("%Y-%m-%d")
        version = f"v1_{today_str}"

    version_dir = artifacts_dir / version
    version_dir.mkdir(parents=True, exist_ok=True)
    print("\n========================================================")
    print(f"Building ExoSignal Artifacts: {version}")
    print(f"Destination: {version_dir.resolve()}")
    print("========================================================\n")

    # 2. Locate and load raw data
    raw_file = Path(raw_path) if raw_path else Path(settings.RAW_DATA_DIR) / "nasa_exoplanet_archive.csv"
    if not raw_file.exists():
        # Fallback to any CSV in raw directory
        candidates = list(Path(settings.RAW_DATA_DIR).glob("*.csv"))
        if not candidates:
            raise FileNotFoundError(f"No raw exoplanet CSV found at {raw_file} or in {settings.RAW_DATA_DIR}")
        raw_file = candidates[0]

    print(f"[1/7] Ingesting raw archive snapshot: {raw_file.name}")
    raw_hash = compute_sha256(raw_file)
    raw_df = pd.read_csv(raw_file)
    print(f"      Loaded {len(raw_df)} rows. SHA256: {raw_hash[:16]}...")

    # 3. Data cleaning and standardization
    print("[2/7] Cleaning, normalizing, and deduplicating...")
    cleaner = DataCleaning()
    cleaned_df = cleaner.clean(raw_df)
    print(f"      Cleaned catalog contains {len(cleaned_df)} unique verified planets.")

    # 4. Feature engineering (Kopparapu HZ, Schulze-Makuch ESI, Infrared Accessibility)
    print("[3/7] Computing published physical metrics (Kopparapu HZ & Schulze-Makuch ESI)...")
    fe = FeatureEngineering()
    featured_df = fe.transform(cleaned_df)

    # 5. ML Anomaly Detection (LOF in-sample & Isolation Forest)
    print("[4/7] Fitting anomaly detection ensemble...")
    detector = AnomalyDetector(contamination=settings.ANOMALY_CONTAMINATION, random_state=settings.RANDOM_STATE)
    detector.fit(featured_df)
    anom_df = detector.predict_anomaly_scores(featured_df)
    model_path = version_dir / "model.joblib"
    detector.save_model(str(model_path))
    print(f"      Saved fitted anomaly model: {model_path.name}")

    # 6. Target Priority Scoring (Heuristic Baseline)
    print("[5/8] Evaluating heuristic target prioritization...")
    scorer = TargetPriorityScorer()
    scored_df = scorer.score(anom_df)

    # 7. Supervised LightGBM Ranking Models (Model A & Model B)
    # 7. Supervised Production Model (Regularized Logistic Regression Variant A) & Reference Ablations
    print("[6/8] Fitting Production Model (Regularized Logistic Regression Variant A)...")
    eligible_df = (
        scored_df[scored_df["eligible_for_transmission"]].copy()
        if "eligible_for_transmission" in scored_df.columns
        else scored_df
    )
    gt_df = generate_ground_truth_labels(eligible_df)

    # Compute Out-Of-Fold predictions grouped by hostname so labelled planets are never scored by models trained on them
    n_pos = int(gt_df["ground_truth_binary"].sum()) if "ground_truth_binary" in gt_df.columns else 0
    if n_pos < 15:
        raise RuntimeError(
            f"Pipeline stopped: Fewer than 15 verified labels exist (found {n_pos}). "
            "Please finish the label review with scripts/review_labels.py before running the pipeline. "
            "A row counts only with its approval in reports/LABEL_REVIEW.md."
        )

    print("      Computing Out-Of-Fold predictions across host star groups...")
    from app.ml.ltr_model import compute_out_of_fold_predictions

    oof_preds = compute_out_of_fold_predictions(eligible_df, feature_variant="A", random_state=settings.RANDOM_STATE)

    # Production Model: Regularized Logistic Regression (Variant A) selected by 25-fold CV
    prod_model = PriorityRanker(model_type="logistic", feature_variant="A", random_state=settings.RANDOM_STATE)
    prod_model.fit(gt_df)
    ltr_model_path = version_dir / "ltr_model.joblib"
    prod_model.save(str(ltr_model_path))

    # Reference Ablations: Variant A and Variant B models retained for benchmark reproducibility
    ltr_model_a = PriorityRanker(model_type="logistic", feature_variant="A", random_state=settings.RANDOM_STATE)
    ltr_model_a.fit(gt_df)
    ltr_model_a_path = version_dir / "ltr_model_a.joblib"
    ltr_model_a.save(str(ltr_model_a_path))

    ltr_model_b = PriorityRanker(model_type="logistic", feature_variant="B", random_state=settings.RANDOM_STATE)
    ltr_model_b.fit(gt_df)
    ltr_model_b_path = version_dir / "ltr_model_b.joblib"
    ltr_model_b.save(str(ltr_model_b_path))

    # Save feature importance breakdowns
    feat_imp_path = version_dir / "ltr_feature_importance.json"
    with open(feat_imp_path, "w") as f:
        json.dump(prod_model.feature_importances, f, indent=2)

    feat_imp_b_path = version_dir / "ltr_feature_importance_b.json"
    with open(feat_imp_b_path, "w") as f:
        json.dump(ltr_model_b.feature_importances, f, indent=2)

    # Score full catalog with Production Model and append deterministic rankings (0 ties in top 50, OOF scores for labelled targets)
    scored_df = prod_model.score_catalog(scored_df, oof_predictions=oof_preds)
    if "eligible_for_transmission" in scored_df.columns:
        scored_df = pd.concat(
            [
                scored_df[scored_df["eligible_for_transmission"]].sort_values("target_priority_score", ascending=False),
                scored_df[~scored_df["eligible_for_transmission"]].sort_values(
                    "target_priority_score", ascending=False
                ),
            ]
        ).reset_index(drop=True)
    print(f"      Saved Production Model: {ltr_model_path.name}")
    print(f"      Saved Reference Variant A: {ltr_model_a_path.name}")
    print(f"      Saved Reference Variant B: {ltr_model_b_path.name}")
    print(
        f"      Top ranking feature: {prod_model.feature_importances['top_features'][0]['feature']} ({prod_model.feature_importances['top_features'][0]['gain_percentage']}%)"
    )

    # 8. Precompute 2D PCA feature projection
    print("[7/8] Precomputing PCA feature projections...")
    precomputed_pca = project_catalog(scored_df)
    with open(version_dir / "precomputed_pca.json", "w") as f:
        json.dump(precomputed_pca, f, indent=2)

    # 8. Precompute system statistics & empirical score histogram
    print("[7/8] Precomputing population statistics and saving artifacts...")
    scores = scored_df["priority_score"].dropna()
    counts, bin_edges = np.histogram(scores, bins=[0, 20, 40, 60, 80, 100])
    priority_histogram = [
        {"range": f"{int(bin_edges[i])}-{int(bin_edges[i + 1])}", "count": int(counts[i])} for i in range(len(counts))
    ]

    precomputed_stats = {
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
    with open(version_dir / "precomputed_stats.json", "w") as f:
        json.dump(precomputed_stats, f, indent=2)

    # 9. Execute ML Ranking Evaluation Benchmark
    print("[8/8] Running ML Ranking Evaluation Benchmark against ground truth...")
    bench_suite = RankingBenchmarkSuite()
    eval_input_df = (
        scored_df[scored_df["eligible_for_transmission"]].copy()
        if "eligible_for_transmission" in scored_df.columns
        else scored_df
    )
    bench_report = bench_suite.run_benchmark(eval_input_df, eval_split="test")
    json_bench, md_bench = bench_suite.save_report(bench_report, version_dir)
    # Also save copy in root artifacts directory for quick access
    bench_suite.save_report(bench_report, artifacts_dir)
    print(
        f"      Benchmark evaluated {bench_report['models_evaluated']} models across {bench_report['primary_protocol']['total_folds']} StratifiedGroupKFold splits."
    )
    print(f"      Saved reports: {version_dir / 'EVALUATION.md'} and {version_dir / 'evaluation.json'}")

    # Save immutable Parquet catalog
    parquet_path = version_dir / "planets.parquet"
    scored_df.to_parquet(parquet_path, index=False)

    # Also keep a legacy CSV in processed dir for backward compatibility
    if artifacts_dir == ARTIFACTS_ROOT:
        legacy_processed_path = Path(settings.PROCESSED_DATA_DIR) / "processed_exoplanets.csv"
        legacy_processed_path.parent.mkdir(parents=True, exist_ok=True)
        # Parquet keeps the typed struct; pandas would write the dict's Python repr, so CSV gets JSON explicitly.
        to_csv_ready(scored_df).to_csv(legacy_processed_path, index=False)

    # Build manifest
    manifest = {
        "artifact_version": version,
        "build_timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "raw_data": {"file": raw_file.name, "sha256": raw_hash, "raw_rows": len(raw_df)},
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
        "scoring_weights": scorer.scoring_config,
        "hz_counts": scored_df["hz_status"].value_counts().to_dict(),
    }
    with open(version_dir / "manifest.json", "w") as f:
        json.dump(manifest, f, indent=2)

    # Also write a copy of ltr_feature_importance to root artifacts dir
    with open(artifacts_dir / "ltr_feature_importance.json", "w") as f:
        json.dump(prod_model.feature_importances, f, indent=2)
    with open(artifacts_dir / "ltr_feature_importance_a.json", "w") as f:
        json.dump(ltr_model_a.feature_importances, f, indent=2)
    with open(artifacts_dir / "ltr_feature_importance_b.json", "w") as f:
        json.dump(ltr_model_b.feature_importances, f, indent=2)

    # The active pointer is changed only by the registry's promotion below (atomic, recorded, recoverable):
    # if registration or promotion fails, the previous version stays active (docs/adr/0008).

    # 10. Auto-register in Model Registry
    print("\n[Registry] Registering artifact version in model registry...")
    try:
        from app.ml.model_registry import ModelRegistry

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
                "total_planets": len(scored_df),
                "raw_rows": len(raw_df),
                "raw_sha256": raw_hash[:16] + "...",
            },
            notes=f"Auto-registered by pipeline build on {datetime.datetime.now(datetime.timezone.utc).isoformat()} - Selected {selected_model_name} (production model)",
        )

        registry.promote(version, reason="Pipeline auto-promotion after successful build")
        print(f"      [OK] Registered and promoted {version} in model registry")
    except Exception as e:  # noqa: BLE001 - logged with traceback; the build stays valid, the version is not promoted
        # Non-fatal: the artifact is built. promote() is all or nothing, so the active version is unchanged.
        logging.getLogger(__name__).warning("Registry registration or promotion failed", exc_info=True)
        print(f"      [WARNING] Registry step failed; {version} is NOT promoted (active version unchanged): {e}")

    print("\nBuild complete!")
    print(f"Artifact Version: {version}")
    print(f"Planets in Parquet: {len(scored_df)}")
    pointer = artifacts_dir / "active_version.txt"
    active = pointer.read_text(encoding="utf-8").strip() if pointer.exists() else None
    print(f"Active version ({pointer}): {active}")
    return version_dir


def inspect_artifacts(version: Optional[str] = None, artifacts_dir: Optional[Path] = None) -> None:
    """Inspect active or specified artifact version."""
    artifacts_dir = artifacts_dir or ARTIFACTS_ROOT
    if not version:
        active_ptr = artifacts_dir / "active_version.txt"
        if not active_ptr.exists():
            print("No active artifact version found.")
            return
        version = active_ptr.read_text().strip()

    v_dir = artifacts_dir / version
    manifest_file = v_dir / "manifest.json"
    if not manifest_file.exists():
        print(f"Manifest not found for version {version} at {manifest_file}")
        return

    with open(manifest_file, "r") as f:
        manifest = json.load(f)

    print("\n========================================================")
    print(f"ExoSignal Artifact Manifest: {version}")
    print("========================================================")
    print(json.dumps(manifest, indent=2))


def inspect_ltr(version: Optional[str] = None, artifacts_dir: Optional[Path] = None) -> None:
    """Inspect Learning-to-Rank (LTR) model feature importances and metadata."""
    artifacts_dir = artifacts_dir or ARTIFACTS_ROOT
    if not version:
        active_ptr = artifacts_dir / "active_version.txt"
        if not active_ptr.exists():
            print("No active artifact version found.")
            return
        version = active_ptr.read_text().strip()

    v_dir = artifacts_dir / version
    feat_file = v_dir / "ltr_feature_importance.json"
    if not feat_file.exists():
        feat_file = artifacts_dir / "ltr_feature_importance.json"

    if not feat_file.exists():
        print(f"LTR feature importance not found for version {version}")
        return

    with open(feat_file, "r") as f:
        feat_data = json.load(f)

    print("\n========================================================")
    print(f"ExoSignal Ranker feature importance ({version})")
    print("========================================================")
    for f in feat_data.get("top_features", []):
        # Only tree models have split counts; a logistic model's importance file has none.
        splits = f" | Splits: {f['split_count']}" if "split_count" in f else ""
        print(
            f"Feature: {f['feature']:<26} | Gain: {f['gain']:<9.1f} | Attribution: {f['gain_percentage']:>5.2f}%{splits}"
        )


def main() -> None:
    parser = argparse.ArgumentParser(description="ExoSignal Offline Build Pipeline")
    subparsers = parser.add_subparsers(dest="command", required=True)

    build_parser = subparsers.add_parser("build", help="Build versioned artifacts from raw data")
    build_parser.add_argument("--version", type=str, help="Artifact version tag (default: v1_YYYY-MM-DD)")
    build_parser.add_argument("--raw-path", type=str, help="Path to raw exoplanet CSV")
    build_parser.add_argument("--artifacts-dir", type=str, default="artifacts", help="Root artifacts directory")

    inspect_parser = subparsers.add_parser("inspect", help="Inspect an artifact version manifest")
    inspect_parser.add_argument("--version", type=str, help="Artifact version tag to inspect")
    inspect_parser.add_argument("--artifacts-dir", type=str, default="artifacts", help="Root artifacts directory")

    eval_parser = subparsers.add_parser("evaluate", help="Run ML ranking evaluation benchmark")
    eval_parser.add_argument("--split", type=str, default="test", choices=["test", "val"], help="Split to evaluate on")
    eval_parser.add_argument("--artifacts-dir", type=str, default="artifacts", help="Root artifacts directory")

    ltr_parser = subparsers.add_parser("ltr", help="Inspect Learning-to-Rank (LTR) model feature importances")
    ltr_parser.add_argument("--version", type=str, help="Artifact version tag to inspect")
    ltr_parser.add_argument("--artifacts-dir", type=str, default="artifacts", help="Root artifacts directory")

    # Model Registry CLI
    reg_parser = subparsers.add_parser("registry", help="Model registry management")
    reg_parser.add_argument(
        "action", choices=["list", "validate", "compare", "rollback"], help="Registry action to perform"
    )
    reg_parser.add_argument("--version", type=str, help="Version tag for validate action")
    reg_parser.add_argument("--version-a", type=str, help="First version for compare")
    reg_parser.add_argument("--version-b", type=str, help="Second version for compare")
    reg_parser.add_argument("--reason", type=str, default="", help="Reason for rollback")
    reg_parser.add_argument("--artifacts-dir", type=str, default="artifacts", help="Root artifacts directory")

    args = parser.parse_args()

    if args.command == "build":
        build_artifacts(version=args.version, raw_path=args.raw_path, artifacts_dir=Path(args.artifacts_dir))
    elif args.command == "inspect":
        inspect_artifacts(version=args.version, artifacts_dir=Path(args.artifacts_dir))
    elif args.command == "evaluate":
        from app.services.data_processor import get_data_processor

        processor = get_data_processor()
        df = processor.get_processed_data()
        suite = RankingBenchmarkSuite()
        report = suite.run_benchmark(df, eval_split=args.split)
        suite.save_report(report, Path(args.artifacts_dir))
        print("\n========================================================")
        print("ExoSignal Primary Protocol: StratifiedGroupKFold (25 Folds, Host-Grouped)")
        print("========================================================")
        for m in report["leaderboard"]:
            p_tsm = m["paired_vs_tsm_ap"]["statement"]
            print(
                f"Model: {m['model_name']:<38} | AP: {m['ap']:.4f} ± {m['ap_std']:.4f} | NDCG@25: {m['ndcg@25']:.4f} | P@10: {m['precision@10']:.4f} | vs TSM: {p_tsm}"
            )

        print("\n========================================================")
        print(f"Secondary Protocol: Leave-One-Host-Out (LOHO, {report['secondary_protocol']['hosts_evaluated']} Hosts)")
        print("========================================================")
        for m in report["secondary_protocol"]["models"]:
            print(
                f"Model: {m['model_name']:<38} | Median Rank: {m['median_rank']:>5.1f} | Top 1%: {m['pct_in_top_1_pct']:>5.1f}% | Top 5%: {m['pct_in_top_5_pct']:>5.1f}% | Top 10%: {m['pct_in_top_10_pct']:>5.1f}%"
            )

        print("\n========================================================")
        print(f"Sanity Check: {report['temporal_sanity_check']['protocol_name'].upper()}")
        print(f"Notice: {report['temporal_sanity_check']['caveat']}")
        print("========================================================")
        for m in report["temporal_sanity_check"]["leaderboard"]:
            print(
                f"Model: {m['model_name']:<38} | P@10: {m['precision@10']:.4f} | NDCG@10: {m['ndcg@10']:.4f} | MAP: {m['map']:.4f} | PR-AUC: {m['pr_auc']:.4f}"
            )
    elif args.command == "ltr":
        inspect_ltr(version=args.version, artifacts_dir=Path(args.artifacts_dir))
    elif args.command == "registry":
        from app.ml.model_registry import ModelRegistry

        registry = ModelRegistry(artifacts_dir=args.artifacts_dir)

        if args.action == "list":
            versions = registry.list_versions()
            if not versions:
                print("No versions registered in the model registry.")
            else:
                print(f"\n{'Version':<20} {'Status':<14} {'NDCG@10':<10} {'MAP':<10} {'Registered':<22}")
                print("-" * 80)
                for v in versions:
                    ndcg = f"{v['ndcg_at_10']:.4f}" if v["ndcg_at_10"] else "N/A"
                    m = f"{v['map']:.4f}" if v["map"] else "N/A"
                    print(f"{v['version']:<20} {v['status']:<14} {ndcg:<10} {m:<10} {v['registered_at']:<22}")

        elif args.action == "validate":
            version = args.version or registry.get_active_version()
            if not version:
                print("No version specified and no active version found.")
                return
            result = registry.validate_integrity(version)
            print(json.dumps(result, indent=2))

        elif args.action == "compare":
            if not args.version_a or not args.version_b:
                print("Both --version-a and --version-b are required for compare.")
                return
            result = registry.compare_versions(args.version_a, args.version_b)
            print(json.dumps(result, indent=2))

        elif args.action == "rollback":
            rolled = registry.rollback(reason=args.reason)
            if rolled:
                print(f"✅ Rolled back to version: {rolled}")
            else:
                print("No previous version available for rollback.")


if __name__ == "__main__":
    main()

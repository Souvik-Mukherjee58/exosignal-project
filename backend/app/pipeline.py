"""Offline data and ML artifact build pipeline for ExoSignal.

Usage:
    python -m app.pipeline build [--version VERSION] [--raw-path PATH]
    python -m app.pipeline inspect [--version VERSION]
"""

import datetime
import json
from pathlib import Path
from typing import Any, Dict, Optional

import pandas as pd

from app.config import settings
from app.integrity import sha256_file
from app.ml.anomaly_detection import AnomalyDetector
from app.ml.evaluation import RankingBenchmarkSuite
from app.ml.ground_truth import generate_ground_truth_labels
from app.ml.ltr_model import PriorityRanker
from app.ml.model_registry import ModelRegistry
from app.pipeline_commands import (
    ARTIFACTS_ROOT,
    argument_parser,
    inspect_artifacts,
    inspect_ltr,
    run_evaluation,
    run_registry_action,
)
from app.pipeline_outputs import (
    build_manifest,
    copy_reports,
    register_and_promote,
    write_legacy_csv,
    write_precomputed,
    write_root_importances,
)
from app.pipeline_publish import MANIFEST, content_hashes, publish, staging_directory
from app.scoring.priority_scorer import TargetPriorityScorer
from app.services.data_cleaning import DataCleaning
from app.services.feature_engineering import FeatureEngineering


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

    The files are written aside and appear as <artifacts>/<version>/ in one rename, so a killed build changes no
    version. Building a version again from the same input changes nothing; from other input it is refused.
    """
    artifacts_dir = artifacts_dir or ARTIFACTS_ROOT
    artifacts_dir.mkdir(parents=True, exist_ok=True)
    # The version active when the build starts: the build promotes only if it is still active at the end (D2-Q3).
    expected_active = ModelRegistry(artifacts_dir=str(artifacts_dir)).get_active_version()

    # 1. Determine artifact version tag
    if not version:
        today_str = datetime.date.today().strftime("%Y-%m-%d")
        version = f"v1_{today_str}"

    version_dir = artifacts_dir / version
    print("\n========================================================")
    print(f"Building ExoSignal Artifacts: {version}")
    print(f"Destination: {version_dir.resolve()}")
    print("========================================================\n")

    with staging_directory(artifacts_dir, version) as staging:
        built = _build_into(staging, version, raw_path, legacy_csv=artifacts_dir == ARTIFACTS_ROOT)
        if not publish(staging, version_dir):
            print(f"      {version} already holds exactly these files: kept")

    # Copies in the root artifacts directory for quick access
    copy_reports(version_dir, artifacts_dir)
    write_root_importances(artifacts_dir, built["prod_model"], built.pop("ltr_model_a"), built.pop("ltr_model_b"))

    # The active pointer is changed only by the registry's promotion below (atomic, recorded, recoverable):
    # if registration or promotion fails, the previous version stays active (docs/adr/0008).

    # 10. Auto-register in Model Registry
    register_and_promote(
        artifacts_dir=artifacts_dir,
        version=version,
        ltr_model_path=version_dir / "ltr_model.joblib",
        parquet_path=version_dir / "planets.parquet",
        expected_active=expected_active,
        **built,
    )

    print("\nBuild complete!")
    print(f"Artifact Version: {version}")
    print(f"Planets in Parquet: {built['total_planets']}")
    pointer = artifacts_dir / "active_version.txt"
    active = pointer.read_text(encoding="utf-8").strip() if pointer.exists() else None
    print(f"Active version ({pointer}): {active}")
    return version_dir


def _build_into(version_dir: Path, version: str, raw_path: Optional[str], *, legacy_csv: bool) -> Dict[str, Any]:
    """Compute and write every file of the version into `version_dir`; returns what publishing and registering need."""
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

    # 8. Precompute the 2D PCA feature projection, then population statistics and the score histogram
    write_precomputed(version_dir, scored_df)

    # 9. Execute ML Ranking Evaluation Benchmark
    print("[8/8] Running ML Ranking Evaluation Benchmark against ground truth...")
    bench_suite = RankingBenchmarkSuite()
    eval_input_df = (
        scored_df[scored_df["eligible_for_transmission"]].copy()
        if "eligible_for_transmission" in scored_df.columns
        else scored_df
    )
    bench_report = bench_suite.run_benchmark(eval_input_df, eval_split="test")
    bench_suite.save_report(bench_report, version_dir)
    print(
        f"      Benchmark evaluated {bench_report['models_evaluated']} models across {bench_report['primary_protocol']['total_folds']} StratifiedGroupKFold splits."
    )
    print("      Saved reports: EVALUATION.md and evaluation.json")

    # Save immutable Parquet catalog
    parquet_path = version_dir / "planets.parquet"
    scored_df.to_parquet(parquet_path, index=False)

    # Also keep a legacy CSV in processed dir for backward compatibility
    if legacy_csv:
        write_legacy_csv(scored_df)

    manifest = build_manifest(
        version=version,
        raw_file=raw_file,
        raw_hash=raw_hash,
        raw_rows=len(raw_df),
        scored_df=scored_df,
        parquet_path=parquet_path,
        model_path=model_path,
        ltr_model_path=ltr_model_path,
        ltr_model_a_path=ltr_model_a_path,
        ltr_model_b_path=ltr_model_b_path,
        prod_model=prod_model,
        bench_report=bench_report,
        scoring_config=scorer.scoring_config,
    )
    manifest["files"] = content_hashes(version_dir)
    with open(version_dir / MANIFEST, "w") as f:
        json.dump(manifest, f, indent=2)
    return {
        "prod_model": prod_model,
        "ltr_model_a": ltr_model_a,
        "ltr_model_b": ltr_model_b,
        "bench_report": bench_report,
        "total_planets": len(scored_df),
        "raw_rows": len(raw_df),
        "raw_hash": raw_hash,
    }


def main() -> None:
    args = argument_parser().parse_args()

    if args.command == "build":
        build_artifacts(version=args.version, raw_path=args.raw_path, artifacts_dir=Path(args.artifacts_dir))
    elif args.command == "inspect":
        inspect_artifacts(version=args.version, artifacts_dir=Path(args.artifacts_dir))
    elif args.command == "evaluate":
        run_evaluation(args.split, Path(args.artifacts_dir))
    elif args.command == "ltr":
        inspect_ltr(version=args.version, artifacts_dir=Path(args.artifacts_dir))
    elif args.command == "registry":
        run_registry_action(args)


if __name__ == "__main__":
    main()

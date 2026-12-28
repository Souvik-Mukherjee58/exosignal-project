"""Inspection, evaluation and registry commands of the pipeline CLI (python -m app.pipeline)."""

import argparse
import json
import sys
from pathlib import Path
from typing import Optional

from app.ml.evaluation import RankingBenchmarkSuite

REGISTRY_CLI_ROLLBACK = "use: python -m app.registry_cli rollback --expected-active <version> --registry-dir <dir>"

ARTIFACTS_ROOT = Path("artifacts")


def argument_parser() -> argparse.ArgumentParser:
    """The commands and options of python -m app.pipeline."""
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
    return parser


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


def run_evaluation(split: str, artifacts_dir: Path) -> None:
    """Run the ranking benchmark on the processed catalog and print its three protocols."""
    from app.services.data_processor import get_data_processor

    processor = get_data_processor()
    df = processor.get_processed_data()
    suite = RankingBenchmarkSuite()
    report = suite.run_benchmark(df, eval_split=split)
    suite.save_report(report, artifacts_dir)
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


def run_registry_action(args: argparse.Namespace) -> None:
    """list, validate, compare or rollback (the `registry` subcommand)."""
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
        # Decision D2-Q3: no rollback without compare-and-swap; the registry CLI is the one safe path.
        print(REGISTRY_CLI_ROLLBACK, file=sys.stderr)
        raise SystemExit(2)

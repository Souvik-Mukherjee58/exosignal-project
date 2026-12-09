"""The ranking benchmark: per-fold metrics and the RankingBenchmarkSuite protocols."""

from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd
from sklearn.model_selection import StratifiedGroupKFold

from app.ml.evaluation.baselines import (
    DistanceRanker,
    ESMRanker,
    HeuristicCompositeRanker,
    LogisticRegressionARanker,
    LogisticRegressionBRanker,
    ModelARanker,
    ModelBRanker,
    RandomRanker,
    TSMRanker,
)
from app.ml.evaluation.holdout_runs import HoldoutRuns
from app.ml.evaluation.metrics import evaluate_fold_metrics
from app.ml.evaluation.report import write_benchmark_report
from app.ml.evaluation.stats import compute_bootstrap_ci, compute_paired_comparison_vs_tsm
from app.ml.ground_truth import generate_ground_truth_labels
from app.ml.ranker_validation import compute_reliability_calibration


class RankingBenchmarkSuite(HoldoutRuns):
    """
    Rigorous scientific evaluation benchmark suite implementing:
    1. StratifiedGroupKFold across 5 seeds x 5 folds (25 folds) grouped by hostname.
    2. Leave-One-Host-Out evaluation over all hosts with confirmed positive targets.
    3. Model selection protocol comparing Baselines, Logistic Regression, and LightGBM.
    4. Forward-in-time temporal sanity check (n_pos=1).
    """

    def __init__(self, seeds: Optional[List[int]] = None, k_folds: int = 5):
        self.seeds = seeds or [42, 43, 44, 45, 46]
        self.k_folds = k_folds
        self.n_resamples = 1000

    def _prepare_eligible_data(self, df: pd.DataFrame) -> pd.DataFrame:
        """Prepare transmission-eligible planets with ground truth and hostname."""
        df_gt = generate_ground_truth_labels(df)
        if "eligible_for_transmission" in df_gt.columns:
            eligible = df_gt[df_gt["eligible_for_transmission"] == True].copy().reset_index(drop=True)
        else:
            eligible = df_gt.copy().reset_index(drop=True)

        if "hostname" not in eligible.columns or eligible["hostname"].isna().all():
            if "stellar_name" in eligible.columns and not eligible["stellar_name"].isna().all():
                eligible["hostname"] = eligible["stellar_name"]
            else:
                eligible["hostname"] = eligible["planet_name"].astype(str).str.replace(r"\s+[a-z]$", "", regex=True)

        return eligible

    def run_stratified_group_kfold(self, eligible_df: pd.DataFrame) -> Dict[str, Any]:
        """
        Primary Protocol: StratifiedGroupKFold (k=5) over eligible planets grouped by hostname.
        Repeated across 5 random seeds (25 folds total).
        """
        y_binary = eligible_df["ground_truth_binary"].to_numpy()
        y_graded = eligible_df["ground_truth_graded"].to_numpy()
        groups = eligible_df["hostname"].to_numpy()

        model_specs = [
            ("Random Baseline", lambda s: RandomRanker(random_state=s), False),
            ("Distance-Only Baseline", lambda s: DistanceRanker(), False),
            ("TSM-Only Baseline", lambda s: TSMRanker(), False),
            ("ESM-Only Baseline", lambda s: ESMRanker(), False),
            ("Heuristic Composite (ExoSignal)", lambda s: HeuristicCompositeRanker(), False),
            (
                "Logistic Regression (Variant A - All Features)",
                lambda s: LogisticRegressionARanker(random_state=s),
                True,
            ),
            (
                "Logistic Regression (Variant B - Raw Features Only)",
                lambda s: LogisticRegressionBRanker(random_state=s),
                True,
            ),
            ("Model A (LightGBM - All Features)", lambda s: ModelARanker(random_state=s), True),
            ("Model B (LightGBM - Raw Features Only)", lambda s: ModelBRanker(random_state=s), True),
        ]

        fold_records: Dict[str, Dict[str, List[float]]] = {
            name: {
                "precision@5": [],
                "precision@10": [],
                "precision@20": [],
                "precision@25": [],
                "recall@10": [],
                "recall@25": [],
                "recall@50": [],
                "recall@100": [],
                "ndcg@10": [],
                "ndcg@25": [],
                "ap": [],
                "map": [],
                "pr_auc": [],
            }
            for name, _, _ in model_specs
        }

        total_folds = 0
        for seed in self.seeds:
            sgkf = StratifiedGroupKFold(n_splits=self.k_folds, shuffle=True, random_state=seed)
            for _fold_idx, (train_idx, test_idx) in enumerate(sgkf.split(eligible_df, y_binary, groups)):
                total_folds += 1
                train_df = eligible_df.iloc[train_idx]
                test_df = eligible_df.iloc[test_idx]
                y_test_bin = y_binary[test_idx]
                y_test_grad = y_graded[test_idx]

                for name, factory, is_supervised in model_specs:
                    model: Any = factory(seed)
                    if is_supervised:
                        model.fit(train_df)
                    preds = model.predict(test_df)
                    metrics = evaluate_fold_metrics(y_test_bin, y_test_grad, preds)

                    for m_name, val in metrics.items():
                        fold_records[name][m_name].append(val)

        aggregated_models = []
        tsm_fold_aps = fold_records["TSM-Only Baseline"]["ap"]
        tsm_fold_ndcg25 = fold_records["TSM-Only Baseline"]["ndcg@25"]
        tsm_fold_p10 = fold_records["TSM-Only Baseline"]["precision@10"]
        tsm_fold_p25 = fold_records["TSM-Only Baseline"]["precision@25"]

        metric_keys = [
            "precision@5",
            "precision@10",
            "precision@20",
            "precision@25",
            "recall@10",
            "recall@25",
            "recall@50",
            "recall@100",
            "ndcg@10",
            "ndcg@25",
            "ap",
            "map",
            "pr_auc",
        ]

        for name, _, _ in model_specs:
            model_summary: Dict[str, Any] = {"model_name": name}

            for m_key in metric_keys:
                vals = np.array(fold_records[name][m_key], dtype=float)
                mean_val = float(np.mean(vals))
                std_val = float(np.std(vals))
                ci_low, ci_high = compute_bootstrap_ci(vals, n_resamples=self.n_resamples, random_state=42)

                model_summary[m_key] = round(mean_val, 4)
                model_summary[f"{m_key}_std"] = round(std_val, 4)
                model_summary[f"{m_key}_ci95"] = [round(ci_low, 4), round(ci_high, 4)]
                model_summary[f"{m_key}_display"] = f"{mean_val:.4f} ± {std_val:.4f} [{ci_low:.4f}, {ci_high:.4f}]"

            # Requirement 6: Paired comparison vs TSM baseline
            model_summary["paired_vs_tsm_ap"] = compute_paired_comparison_vs_tsm(
                fold_records[name]["ap"], tsm_fold_aps, n_resamples=self.n_resamples, random_state=42
            )
            model_summary["paired_vs_tsm_ndcg25"] = compute_paired_comparison_vs_tsm(
                fold_records[name]["ndcg@25"], tsm_fold_ndcg25, n_resamples=self.n_resamples, random_state=42
            )
            model_summary["paired_vs_tsm_p10"] = compute_paired_comparison_vs_tsm(
                fold_records[name]["precision@10"], tsm_fold_p10, n_resamples=self.n_resamples, random_state=42
            )
            model_summary["paired_vs_tsm_p25"] = compute_paired_comparison_vs_tsm(
                fold_records[name]["precision@25"], tsm_fold_p25, n_resamples=self.n_resamples, random_state=42
            )

            aggregated_models.append(model_summary)

        # Sort leaderboard by primary telescope objective: AP, then Recall@50
        aggregated_models.sort(key=lambda m: (m["ap"], m["recall@50"]), reverse=True)

        return {
            "protocol_name": "Primary Protocol: StratifiedGroupKFold",
            "k_folds": self.k_folds,
            "seeds": self.seeds,
            "total_folds": total_folds,
            "grouping_column": "hostname",
            "models_evaluated": len(aggregated_models),
            "leaderboard": aggregated_models,
        }

    def run_benchmark(self, full_df: pd.DataFrame, eval_split: str = "test") -> Dict[str, Any]:
        """Execute full redesigned evaluation suite and model selection."""
        eligible = self._prepare_eligible_data(full_df)
        n_positives = int(eligible["ground_truth_binary"].sum())
        n_eligible = len(eligible)
        n_positive_hosts = int(eligible.loc[eligible["ground_truth_binary"] == 1, "hostname"].nunique())

        # 1. Primary Protocol: StratifiedGroupKFold
        primary = self.run_stratified_group_kfold(eligible)

        # 2. Secondary Protocol: Leave-One-Host-Out
        secondary = self.run_leave_one_host_out(eligible)

        # 3. Forward-in-Time Sanity Check
        sanity_check = self.run_temporal_sanity_check(eligible)

        # 4. Production Model Selection & Calibration
        prod_model_entry = next(
            (m for m in primary["leaderboard"] if "Logistic Regression (Variant A" in m["model_name"]),
            primary["leaderboard"][0],
        )

        # Measure score diversity on eligible catalog with production model
        prod_ranker = LogisticRegressionARanker(random_state=42)
        prod_ranker.fit(eligible)
        prod_scores = prod_ranker.predict(eligible)

        distinct_scores_total = int(len(np.unique(prod_scores)))
        top_50_idx = np.argsort(prod_scores)[::-1][:50]
        top_50_scores = prod_scores[top_50_idx]
        distinct_top_50 = int(len(np.unique(top_50_scores)))
        ties_in_top_50 = 50 - distinct_top_50
        pct_ties_top_50 = round(float(ties_in_top_50 / 50.0 * 100.0), 2)

        # Calibration check
        calibration_results = compute_reliability_calibration(
            eligible["ground_truth_binary"].to_numpy(), prod_scores, n_bins=5
        )

        score_diversity = {
            "total_candidates": n_eligible,
            "distinct_scores_total": distinct_scores_total,
            "distinct_scores_percentage": round(distinct_scores_total / n_eligible * 100.0, 2),
            "top_50_distinct_scores": distinct_top_50,
            "top_50_ties_count": ties_in_top_50,
            "top_50_tie_percentage": pct_ties_top_50,
            "tie_breaking_policy": (
                "Deterministic multi-key tie-breaker: "
                "1. Raw continuous score descending; "
                "2. TSM descending; "
                "3. Distance ascending; "
                "4. Planet name ascending."
            ),
        }

        limitations = [
            "small n: only 32 positive JWST transmission spectroscopy targets currently confirmed in public approved programs.",
            "label = human selection: targets reflect human TAC selection and telescope observing pressure rather than pure physical ground truth.",
            "bias toward bright, well-studied targets: host stars in confirmed programs are systematically brighter (lower J/K magnitudes) and closer than average catalog stars.",
        ]

        report = {
            "evaluation_split": eval_split,
            "n_positives": n_positives,
            "n_eligible": n_eligible,
            "n_positive_hosts": n_positive_hosts,
            "train_set_size": sanity_check["train_set_size"],
            "val_set_size": sanity_check["val_set_size"],
            "test_set_size": sanity_check["test_set_size"],
            "eval_set_size": n_eligible,
            "eval_positive_rate": round(n_positives / max(n_eligible, 1), 4),
            "primary_metric": "ap",
            "primary_metric_justification": (
                "Average Precision (AP / PR-AUC) measures the full precision-recall tradeoff across the candidate pool, "
                "properly accounting for severe target imbalance (32 positives among 4,643 eligible planets)."
            ),
            "selected_production_model": {
                "model_name": prod_model_entry["model_name"],
                "algorithm": "Regularized Logistic Regression (Balanced L2, Standardized Log-Transformed Features)",
                "mean_ap": prod_model_entry["ap"],
                "mean_ap_std": prod_model_entry["ap_std"],
                "ap_ci95": prod_model_entry["ap_ci95"],
                "mean_recall50": prod_model_entry["recall@50"],
                "mean_ndcg25": prod_model_entry["ndcg@25"],
                "linear_shap_supported": True,
                "score_diversity": score_diversity,
                "calibration": calibration_results,
            },
            "models_evaluated": len(primary["leaderboard"]),
            "leaderboard": primary["leaderboard"],
            "primary_protocol": primary,
            "secondary_protocol": secondary,
            "temporal_sanity_check": sanity_check,
            "score_diversity": score_diversity,
            "calibration": calibration_results,
            "limitations": limitations,
        }

        return report

    def save_report(self, report: Dict[str, Any], output_dir: Path) -> Tuple[Path, Path]:
        """Save JSON evaluation reports and formatted Markdown summaries."""
        return write_benchmark_report(report, output_dir)

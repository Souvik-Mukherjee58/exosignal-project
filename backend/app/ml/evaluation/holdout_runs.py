"""The benchmark's hold-out protocols: leave-one-host-out and the temporal sanity check (moved from suite.py)."""

from typing import Any, Dict, List

import numpy as np
import pandas as pd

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
from app.ml.evaluation.metrics import evaluate_fold_metrics
from app.ml.evaluation.splits import split_temporal_dataset


class HoldoutRuns:
    """The leave-one-host-out and temporal hold-out runs of RankingBenchmarkSuite (moved verbatim)."""

    def run_leave_one_host_out(self, eligible_df: pd.DataFrame) -> Dict[str, Any]:
        """
        Secondary Protocol: Leave-One-Host-Out over hosts with confirmed positives.
        Reports rank of held-out positive targets among all eligible candidates.
        """
        n_eligible = len(eligible_df)
        pos_mask = eligible_df["ground_truth_binary"] == 1
        pos_hosts = sorted(eligible_df.loc[pos_mask, "hostname"].unique())

        model_specs = [
            ("Random Baseline", lambda: RandomRanker(random_state=42), False),
            ("Distance-Only Baseline", lambda: DistanceRanker(), False),
            ("TSM-Only Baseline", lambda: TSMRanker(), False),
            ("ESM-Only Baseline", lambda: ESMRanker(), False),
            ("Heuristic Composite (ExoSignal)", lambda: HeuristicCompositeRanker(), False),
            (
                "Logistic Regression (Variant A - All Features)",
                lambda: LogisticRegressionARanker(random_state=42),
                True,
            ),
            (
                "Logistic Regression (Variant B - Raw Features Only)",
                lambda: LogisticRegressionBRanker(random_state=42),
                True,
            ),
            ("Model A (LightGBM - All Features)", lambda: ModelARanker(random_state=42), True),
            ("Model B (LightGBM - Raw Features Only)", lambda: ModelBRanker(random_state=42), True),
        ]

        results: List[Dict[str, Any]] = []
        top_1_cutoff = int(np.ceil(0.01 * n_eligible))
        top_5_cutoff = int(np.ceil(0.05 * n_eligible))
        top_10_cutoff = int(np.ceil(0.10 * n_eligible))

        for name, factory, is_supervised in model_specs:
            held_out_ranks = []

            for host in pos_hosts:
                train_df = eligible_df[eligible_df["hostname"] != host]
                model: Any = factory()
                if is_supervised:
                    model.fit(train_df)

                preds = model.predict(eligible_df)
                ranks = pd.Series(preds).rank(ascending=False, method="min").to_numpy()

                host_pos_indices = eligible_df[
                    (eligible_df["hostname"] == host) & (eligible_df["ground_truth_binary"] == 1)
                ].index

                for idx in host_pos_indices:
                    held_out_ranks.append(int(ranks[idx]))

            ranks_arr = np.array(held_out_ranks, dtype=int)
            median_rank = float(np.median(ranks_arr)) if len(ranks_arr) > 0 else 0.0
            mean_rank = float(np.mean(ranks_arr)) if len(ranks_arr) > 0 else 0.0

            pct_top_1 = float(np.mean(ranks_arr <= top_1_cutoff) * 100.0) if len(ranks_arr) > 0 else 0.0
            pct_top_5 = float(np.mean(ranks_arr <= top_5_cutoff) * 100.0) if len(ranks_arr) > 0 else 0.0
            pct_top_10 = float(np.mean(ranks_arr <= top_10_cutoff) * 100.0) if len(ranks_arr) > 0 else 0.0

            results.append(
                {
                    "model_name": name,
                    "held_out_positives_count": len(ranks_arr),
                    "median_rank": round(median_rank, 1),
                    "mean_rank": round(mean_rank, 1),
                    "pct_in_top_1_pct": round(pct_top_1, 2),
                    "pct_in_top_5_pct": round(pct_top_5, 2),
                    "pct_in_top_10_pct": round(pct_top_10, 2),
                }
            )

        results.sort(key=lambda m: (float(m["median_rank"]), -float(m["pct_in_top_1_pct"])))

        return {
            "protocol_name": "Secondary Protocol: Leave-One-Host-Out",
            "eligible_candidates_per_fold": n_eligible,
            "hosts_evaluated": len(pos_hosts),
            "top_1_pct_rank_cutoff": top_1_cutoff,
            "top_5_pct_rank_cutoff": top_5_cutoff,
            "top_10_pct_rank_cutoff": top_10_cutoff,
            "models": results,
        }

    def run_temporal_sanity_check(self, eligible_df: pd.DataFrame) -> Dict[str, Any]:
        """
        Forward-in-Time Sanity Check (n_pos=1).
        Clearly labelled as a sanity check, strictly never used for model selection.
        """
        train_df, val_df, test_df = split_temporal_dataset(eligible_df)
        y_test_bin = test_df["ground_truth_binary"].to_numpy()
        y_test_grad = test_df["ground_truth_graded"].to_numpy()

        n_pos_test = int(np.sum(y_test_bin > 0))

        prod_model = LogisticRegressionARanker(random_state=42)
        prod_model.fit(train_df, val_df)

        model_a = ModelARanker(random_state=42)
        model_a.fit(train_df, val_df)

        model_b = ModelBRanker(random_state=42)
        model_b.fit(train_df, val_df)

        models = [
            RandomRanker(random_state=42),
            DistanceRanker(),
            TSMRanker(),
            ESMRanker(),
            HeuristicCompositeRanker(),
            prod_model,
            model_a,
            model_b,
        ]

        leaderboard = []
        for m in models:
            m_any: Any = m
            preds = m_any.predict(test_df)
            metrics = evaluate_fold_metrics(y_test_bin, y_test_grad, preds)
            row_dict: Dict[str, Any] = dict(metrics)
            row_dict["model_name"] = str(getattr(m, "name", "Model"))
            leaderboard.append(row_dict)

        leaderboard.sort(key=lambda m: (m["precision@10"], m["map"]), reverse=True)

        return {
            "protocol_name": "forward-in-time sanity check (n_pos=1)",
            "status": "sanity_check_only",
            "caveat": (
                "Strictly a forward-in-time sanity check (n_pos=1 in test split, LP 791-18 d). "
                "Never used for model selection or statistical inference."
            ),
            "train_set_size": len(train_df),
            "val_set_size": len(val_df),
            "test_set_size": len(test_df),
            "n_positives_test": n_pos_test,
            "leaderboard": leaderboard,
        }

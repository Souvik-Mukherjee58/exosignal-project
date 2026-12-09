"""Catalog scoring, linear SHAP, evaluation and saving for PriorityRanker (moved from app.ml.ltr_model)."""

from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, Optional, Tuple

import joblib
import numpy as np
import pandas as pd

from app.ml.ground_truth import generate_ground_truth_labels, get_kempton_size_class_and_threshold
from app.ml.ranker_features import FEATURE_NAMES_VARIANT_A as FEATURE_NAMES_VARIANT_A
from app.ml.ranker_features import FEATURE_NAMES_VARIANT_B as FEATURE_NAMES_VARIANT_B

# Moved to app.ml.ranker_features; re-exported here so callers are unchanged.
from app.ml.ranker_features import LTR_FEATURE_NAMES as LTR_FEATURE_NAMES
from app.ml.ranker_features import PROXY_LEAKAGE_FEATURES as PROXY_LEAKAGE_FEATURES
from app.ml.ranker_features import RAW_INPUT_COLUMNS as RAW_INPUT_COLUMNS
from app.ml.ranker_features import RankerFeatureExtractor as RankerFeatureExtractor
from app.ml.ranker_validation import compute_out_of_fold_predictions as compute_out_of_fold_predictions

# Moved to app.ml.ranker_validation; re-exported here so callers are unchanged.
from app.ml.ranker_validation import compute_reliability_calibration as compute_reliability_calibration


class RankerScoring:
    """PriorityRanker's catalog scoring, linear SHAP, evaluation and save, moved verbatim; PriorityRanker inherits them."""

    if TYPE_CHECKING:  # provided by the subclass; declared for the type checker only
        model: Any
        model_type: str
        feature_variant: str
        random_state: int
        feature_extractor: Any
        is_fitted: bool
        hyperparameters: Dict[str, Any]
        training_metadata: Dict[str, Any]
        feature_importances: Dict[str, Any]

        def predict_raw_scores(self, df: pd.DataFrame) -> np.ndarray: ...
        def predict_priority_scores(self, df: pd.DataFrame) -> np.ndarray: ...

    def score_catalog(self, df: pd.DataFrame, oof_predictions: Optional[Dict[str, float]] = None) -> pd.DataFrame:
        """
        Augment catalog with LTR priority scores and deterministic rankings.
        - Labelled planets (already_observed_jwst == True): scored via out-of-fold cross-validation.
        - Unlabelled candidates: scored via production model.
        - Main recommendation ranks: priority_rank (1..N_unobserved) for unobserved targets.
        - Validation ranks: oof_ml_rank (1..N_eligible) for all eligible candidates.
        - Percentile rank: 'Top X.X% of 4,643 eligible planets'.
        """
        df = df.copy()
        if "already_observed_jwst" not in df.columns:
            df = generate_ground_truth_labels(df)

        raw_in_sample = self.predict_raw_scores(df)
        df["in_sample_priority_score"] = raw_in_sample * 100.0

        eligible_mask = (
            df["eligible_for_transmission"] == True
            if "eligible_for_transmission" in df.columns
            else pd.Series(True, index=df.index)
        )

        # If oof_predictions not passed, compute if eligible planets exist
        if oof_predictions is None:
            if eligible_mask.any():
                oof_predictions = compute_out_of_fold_predictions(
                    df[eligible_mask], feature_variant=self.feature_variant, random_state=self.random_state
                )
            else:
                oof_predictions = {}

        # Assign OOF scores
        clean_names = df["planet_name"].astype(str).str.strip()
        oof_series = clean_names.map(oof_predictions)
        df["oof_raw_score"] = oof_series
        df["oof_priority_score"] = oof_series * 100.0

        # For labelled planets, score MUST be out-of-fold
        is_observed = df["already_observed_jwst"] == True
        final_scores = np.where(
            is_observed & df["oof_priority_score"].notna(), df["oof_priority_score"], df["in_sample_priority_score"]
        )
        df["priority_score"] = final_scores
        df["ml_priority_score"] = final_scores

        df["ml_rank"] = np.nan
        df["oof_ml_rank"] = np.nan
        df["priority_rank"] = np.nan
        df["unobserved_rank"] = np.nan
        df["heuristic_rank"] = np.nan
        df["rank_delta"] = np.nan
        df["percentile_rank"] = np.nan
        df["percentile_rank_string"] = None

        if eligible_mask.any():
            elig_df = df[eligible_mask].copy()
            n_eligible = len(elig_df)

            tsm_col = elig_df.get(
                "tsm", elig_df.get("transmission_spectroscopy_metric", pd.Series(0.0, index=elig_df.index))
            )
            dist_col = elig_df.get("distance", pd.Series(9999.0, index=elig_df.index))
            elig_df["_tsm_sort"] = pd.to_numeric(tsm_col, errors="coerce").fillna(0.0)
            elig_df["_dist_sort"] = pd.to_numeric(dist_col, errors="coerce").fillna(9999.0)

            # Global rank across all eligible candidates using final score
            elig_df = elig_df.sort_values(
                by=["priority_score", "_tsm_sort", "_dist_sort", "planet_name"], ascending=[False, False, True, True]
            )
            global_ranks = pd.Series(np.arange(1, n_eligible + 1), index=elig_df.index)
            df.loc[elig_df.index, "oof_ml_rank"] = global_ranks
            df.loc[elig_df.index, "ml_rank"] = global_ranks
            df.loc[elig_df.index, "priority_rank"] = global_ranks

            # Percentile ranks: Top X.X% of 4,643 eligible
            percentiles = np.maximum(0.1, np.round((global_ranks / float(n_eligible)) * 100.0, 1))
            df.loc[elig_df.index, "percentile_rank"] = percentiles
            df.loc[elig_df.index, "percentile_rank_string"] = [
                f"Top {p:.1f}% of {n_eligible:,} eligible" for p in percentiles
            ]

            # Priority rank for unobserved candidates (Recommendation order 1..N_unobserved)
            unobserved_mask = eligible_mask & (~df["already_observed_jwst"])
            if unobserved_mask.any():
                unobs_df = df[unobserved_mask].copy()
                tsm_u = unobs_df.get(
                    "tsm", unobs_df.get("transmission_spectroscopy_metric", pd.Series(0.0, index=unobs_df.index))
                )
                dist_u = unobs_df.get("distance", pd.Series(9999.0, index=unobs_df.index))
                unobs_df["_tsm_sort"] = pd.to_numeric(tsm_u, errors="coerce").fillna(0.0)
                unobs_df["_dist_sort"] = pd.to_numeric(dist_u, errors="coerce").fillna(9999.0)
                unobs_df = unobs_df.sort_values(
                    by=["priority_score", "_tsm_sort", "_dist_sort", "planet_name"],
                    ascending=[False, False, True, True],
                )
                unobs_ranks = pd.Series(np.arange(1, len(unobs_df) + 1), index=unobs_df.index)
                df.loc[unobs_df.index, "unobserved_rank"] = unobs_ranks

            if "target_priority_score" in df.columns:
                df.loc[eligible_mask, "heuristic_rank"] = (
                    df.loc[eligible_mask, "target_priority_score"].rank(ascending=False, method="first").astype(int)
                )
                df.loc[eligible_mask, "rank_delta"] = (
                    df.loc[eligible_mask, "heuristic_rank"] - df.loc[eligible_mask, "oof_ml_rank"]
                )
            else:
                df.loc[eligible_mask, "heuristic_rank"] = df.loc[eligible_mask, "oof_ml_rank"]
                df.loc[eligible_mask, "rank_delta"] = 0

        # Ensure Kempton size class and threshold columns are present
        if "kempton_size_class" not in df.columns or "tsm_threshold" not in df.columns:
            sc_list, th_list = [], []
            for r in df.get("planet_radius", pd.Series(np.nan, index=df.index)):
                sc, th = get_kempton_size_class_and_threshold(r)
                sc_list.append(sc)
                th_list.append(th)
            df["kempton_size_class"] = sc_list
            df["tsm_threshold"] = th_list

        df["heuristic_habitability_score"] = (
            df["target_priority_score"] if "target_priority_score" in df.columns else np.nan
        )

        return df

    def get_linear_shap(self, x_scaled: np.ndarray) -> Tuple[np.ndarray, float, float]:
        """
        Compute exact linear SHAP feature attributions:
        phi_i(x) = w_i * (x_i - mean_i)
        base_value = w^T * mean + b
        predicted_margin = w^T * x + b
        Guarantees sum(phi_i) + base_value = predicted_margin to machine epsilon precision (< 1e-14).
        """
        if self.model_type != "logistic":
            raise ValueError("get_linear_shap is only available for Logistic Regression models")

        coef = self.model.coef_[0]
        intercept = float(self.model.intercept_[0])
        bg_mean = self.feature_extractor.background_mean
        if bg_mean is None:
            bg_mean = np.zeros_like(coef)

        base_value_raw = float(np.dot(coef, bg_mean) + intercept)
        predicted_margin = float(np.dot(coef, x_scaled) + intercept)
        shap_values = coef * (x_scaled - bg_mean)

        return shap_values, base_value_raw, predicted_margin

    def evaluate(self, test_df: pd.DataFrame) -> Dict[str, float]:
        """Evaluate model ranking predictions on test_df against ground truth."""
        if not self.is_fitted:
            raise ValueError("Model must be fitted before evaluation.")
        if "ground_truth_binary" not in test_df.columns:
            test_df = generate_ground_truth_labels(test_df)

        scores = self.predict_priority_scores(test_df)
        y_binary = test_df["ground_truth_binary"].to_numpy()
        y_graded = test_df.get("ground_truth_graded", test_df["ground_truth_binary"]).to_numpy()

        from app.ml.evaluation import mean_average_precision, ndcg_at_k, pr_auc_score, precision_at_k, recall_at_k

        return {
            "precision@5": round(precision_at_k(y_binary, scores, k=5), 4),
            "precision@10": round(precision_at_k(y_binary, scores, k=10), 4),
            "precision@20": round(precision_at_k(y_binary, scores, k=20), 4),
            "recall@10": round(recall_at_k(y_binary, scores, k=10), 4),
            "recall@25": round(recall_at_k(y_binary, scores, k=25), 4),
            "recall@50": round(recall_at_k(y_binary, scores, k=50), 4),
            "ndcg@10": round(ndcg_at_k(y_graded, scores, k=10), 4),
            "map": round(mean_average_precision(y_binary, scores), 4),
            "pr_auc": round(pr_auc_score(y_binary, scores), 4),
        }

    def save(self, filepath: str) -> None:
        """Serialize model bundle, extractor, and metadata to disk."""
        if not self.is_fitted:
            raise ValueError("Cannot save unfitted model")

        path = Path(filepath)
        path.parent.mkdir(parents=True, exist_ok=True)

        bundle = {
            "model": self.model,
            "model_type": self.model_type,
            "feature_extractor": self.feature_extractor,
            "hyperparameters": self.hyperparameters,
            "training_metadata": self.training_metadata,
            "feature_importances": self.feature_importances,
        }
        joblib.dump(bundle, str(path))

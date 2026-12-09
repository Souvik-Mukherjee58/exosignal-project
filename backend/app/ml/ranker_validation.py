"""Reliability calibration bins and host-grouped out-of-fold predictions for the ranker (moved from app.ml.ltr_model)."""

from typing import Any, Dict

import numpy as np
import pandas as pd
from sklearn.model_selection import StratifiedGroupKFold

from app.ml.ground_truth import generate_ground_truth_labels


def compute_reliability_calibration(y_true: np.ndarray, y_score: np.ndarray, n_bins: int = 5) -> Dict[str, Any]:
    """
    Compute reliability diagram / calibration bins.
    Explicitly clarifies that scores are monotonic ranking scores rather than probabilities.
    """
    bins = np.linspace(0.0, 1.0, n_bins + 1)
    bin_results = []

    for i in range(n_bins):
        low, high = bins[i], bins[i + 1]
        mask = (y_score >= low) & (y_score <= high if i == n_bins - 1 else y_score < high)
        cnt = int(np.sum(mask))
        if cnt > 0:
            mean_score = float(np.mean(y_score[mask]))
            empirical_rate = float(np.mean(y_true[mask]))
        else:
            mean_score = float((low + high) / 2.0)
            empirical_rate = 0.0

        bin_results.append(
            {
                "bin_range": f"[{low:.2f}, {high:.2f}]",
                "planet_count": cnt,
                "mean_priority_score": round(mean_score, 4),
                "empirical_positive_rate": round(empirical_rate, 4),
            }
        )

    return {
        "reliability_bins": bin_results,
        "calibration_nature": "monotonic_ranking_score",
        "calibration_statement": (
            "Scores represent prioritized ranking scores designed for spectroscopic telescope follow-up, "
            "NOT uncalibrated posterior probabilities. Because balanced class weighting (class_weight='balanced') "
            "was applied to address severe 0.69% positive prevalence, output scores strictly optimize target ordering."
        ),
    }


def compute_out_of_fold_predictions(
    df: pd.DataFrame, feature_variant: str = "A", n_splits: int = 5, random_state: int = 42
) -> Dict[str, float]:
    """
    Perform StratifiedGroupKFold cross-validation over transmission-eligible planets grouped by hostname.
    Returns mapping of planet_name -> out_of_fold_probability (in [0.0, 1.0]).
    Ensures no planet (and no host star system) is ever scored by a model trained on it.
    """
    df_eval = df.copy()
    if "ground_truth_binary" not in df_eval.columns:
        df_eval = generate_ground_truth_labels(df_eval)

    y_bin = df_eval["ground_truth_binary"].to_numpy()
    if "hostname" not in df_eval.columns or df_eval["hostname"].isna().all():
        if "stellar_name" in df_eval.columns and not df_eval["stellar_name"].isna().all():
            df_eval["hostname"] = df_eval["stellar_name"]
        else:
            df_eval["hostname"] = df_eval["planet_name"].astype(str).str.replace(r"\s+[a-z]$", "", regex=True)

    groups = df_eval["hostname"].to_numpy()
    from app.ml.ltr_model import PriorityRanker  # imported here: ltr_model imports this module at its top

    sgkf = StratifiedGroupKFold(n_splits=n_splits, shuffle=True, random_state=random_state)

    oof_preds = np.zeros(len(df_eval), dtype=float)

    for train_idx, val_idx in sgkf.split(df_eval, y_bin, groups):
        train_df = df_eval.iloc[train_idx].copy().reset_index(drop=True)
        val_df = df_eval.iloc[val_idx].copy().reset_index(drop=True)

        fold_model = PriorityRanker(model_type="logistic", feature_variant=feature_variant, random_state=random_state)
        fold_model.fit(train_df)
        oof_preds[val_idx] = fold_model.predict_raw_scores(val_df)

    planet_names = df_eval["planet_name"].astype(str).str.strip().tolist()
    return dict(zip(planet_names, oof_preds))

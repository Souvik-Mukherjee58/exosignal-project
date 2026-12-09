"""The claims in PriorityRanker.score_catalog's docstring, each checked.

The catalog is the committed processed catalog (read only); the out-of-fold map passed in is SYNTHETIC TEST DATA
(made-up probabilities), so the test does not depend on cross-validation.
"""

import numpy as np
import pandas as pd
import pytest

from app.ml.ground_truth import generate_ground_truth_labels
from app.ml.ltr_model import PriorityRanker
from app.services.data_processor import get_data_processor


@pytest.fixture(scope="module")
def scored() -> pd.DataFrame:
    catalog = generate_ground_truth_labels(get_data_processor().get_processed_data())
    eligible = catalog[catalog["eligible_for_transmission"].eq(True)]
    sample = pd.concat(
        [
            eligible[eligible["already_observed_jwst"].eq(True)].head(20),
            eligible[eligible["already_observed_jwst"].eq(False)].head(60),
            catalog[catalog["eligible_for_transmission"].eq(False)].head(10),
        ]
    ).reset_index(drop=True)
    model = PriorityRanker(model_type="logistic", feature_variant="A", random_state=42)
    model.fit(catalog)
    eligible_names = sample.loc[sample["eligible_for_transmission"].eq(True), "planet_name"]
    oof = {
        str(name).strip(): 0.01 * (i + 1) for i, name in enumerate(eligible_names)
    }  # SYNTHETIC TEST DATA (every eligible planet, as in production)
    return model.score_catalog(sample, oof_predictions=oof)


def test_labelled_planets_are_scored_out_of_fold(scored: pd.DataFrame) -> None:
    observed = scored[scored["already_observed_jwst"].eq(True)]
    assert len(observed) == 20
    np.testing.assert_allclose(observed["priority_score"], observed["oof_priority_score"], rtol=0, atol=1e-12)
    assert not np.allclose(observed["priority_score"], observed["in_sample_priority_score"])


def test_unlabelled_candidates_are_scored_by_the_production_model(scored: pd.DataFrame) -> None:
    unobserved = scored[scored["already_observed_jwst"].eq(False)]
    np.testing.assert_allclose(unobserved["priority_score"], unobserved["in_sample_priority_score"], rtol=0, atol=0)


def test_priority_rank_and_oof_ml_rank_run_over_all_eligible_planets(scored: pd.DataFrame) -> None:
    eligible = scored[scored["eligible_for_transmission"].eq(True)]
    assert sorted(eligible["priority_rank"].astype(int)) == list(range(1, 81))
    assert sorted(eligible["oof_ml_rank"].astype(int)) == list(range(1, 81))
    assert scored.loc[scored["eligible_for_transmission"].eq(False), "priority_rank"].isna().all()


def test_unobserved_rank_runs_over_unobserved_eligible_planets(scored: pd.DataFrame) -> None:
    unobserved = scored[(scored["eligible_for_transmission"].eq(True)) & (scored["already_observed_jwst"].eq(False))]
    assert sorted(unobserved["unobserved_rank"].astype(int)) == list(range(1, 61))
    assert scored.loc[scored["already_observed_jwst"].eq(True), "unobserved_rank"].isna().all()


def test_the_percentile_string_names_the_eligible_count(scored: pd.DataFrame) -> None:
    first = scored.loc[scored["priority_rank"] == 1].iloc[0]
    assert first["percentile_rank"] == pytest.approx(1.2, abs=1e-12)  # rank 1 of 80 -> 1.25 -> rounds to 1.2
    assert first["percentile_rank_string"] == "Top 1.2% of 80 eligible"


# ── predict_raw_scores, predict_priority_scores, compute_reliability_calibration ─────────────────────────────


def test_priority_scores_are_the_raw_probabilities_times_100_clipped(scored: pd.DataFrame) -> None:
    catalog = generate_ground_truth_labels(get_data_processor().get_processed_data()).head(200)
    model = PriorityRanker(model_type="logistic", feature_variant="A", random_state=42)
    model.fit(generate_ground_truth_labels(get_data_processor().get_processed_data()))
    raw = model.predict_raw_scores(catalog)
    assert raw.min() >= 0.0 and raw.max() <= 1.0
    np.testing.assert_array_equal(model.predict_priority_scores(catalog), np.clip(raw * 100.0, 0.0, 100.0))


def test_reliability_bins_say_the_scores_are_ranking_scores() -> None:
    from app.ml.ranker_validation import compute_reliability_calibration

    y_true = np.array([0, 1, 0, 1, 1])  # SYNTHETIC TEST DATA
    y_score = np.array([0.1, 0.3, 0.5, 0.9, 1.0])
    result = compute_reliability_calibration(y_true, y_score, n_bins=2)
    assert result["calibration_nature"] == "monotonic_ranking_score"
    assert "NOT uncalibrated posterior probabilities" in result["calibration_statement"]
    bins = result["reliability_bins"]
    assert [(b["bin_range"], b["planet_count"]) for b in bins] == [("[0.00, 0.50]", 2), ("[0.50, 1.00]", 3)]
    assert [b["mean_priority_score"] for b in bins] == pytest.approx([0.2, 0.8], abs=1e-12)
    assert [b["empirical_positive_rate"] for b in bins] == pytest.approx([0.5, 0.6667], abs=1e-12)

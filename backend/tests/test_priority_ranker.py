"""PriorityRanker naming: the binary classifier used as a ranker, and the old names that pickled artifacts need."""

from pathlib import Path

import numpy as np
import pytest

from app.artifacts import resolve_active_artifact
from app.ml import ltr_model
from app.ml.evaluation import split_temporal_dataset
from app.ml.ground_truth import generate_ground_truth_labels
from app.ml.ltr_model import PriorityRanker, RankerFeatureExtractor
from app.services.data_processor import get_data_processor

ARTIFACTS_DIR = Path(__file__).resolve().parent.parent / "artifacts"


@pytest.fixture(scope="module")
def labelled_catalog():
    return generate_ground_truth_labels(get_data_processor().get_processed_data())


def test_old_names_are_plain_aliases_of_the_new_classes():
    # joblib stores classes by name, so an artifact pickled under an old name must resolve to the same class.
    assert ltr_model.ExoSignalLTRModel is PriorityRanker
    assert ltr_model.ExoSignalClassifierRanker is PriorityRanker
    assert ltr_model.LTRFeatureExtractor is RankerFeatureExtractor


def test_active_artifact_still_loads_and_scores(labelled_catalog):
    active_version = (ARTIFACTS_DIR / "active_version.txt").read_text().strip()
    artifact = ARTIFACTS_DIR / active_version / "ltr_model.joblib"

    recorded = resolve_active_artifact(ARTIFACTS_DIR).expected_sha256("ltr_model.joblib")
    ranker = PriorityRanker.load(str(artifact), expected_sha256=recorded)

    assert ranker.is_fitted
    assert isinstance(ranker.feature_extractor, RankerFeatureExtractor)
    scores = ranker.predict_priority_scores(labelled_catalog.head(25))
    assert len(scores) == 25
    assert np.all((scores >= 0.0) & (scores <= 100.0))


def test_split_count_is_only_reported_for_lightgbm(labelled_catalog):
    train_df, _, _ = split_temporal_dataset(labelled_catalog)

    logistic = PriorityRanker(model_type="logistic").fit(train_df)
    boosted = PriorityRanker(model_type="lightgbm", n_estimators=10).fit(train_df)

    # A logistic model has no splits; a constant 1 there would read as a real count.
    assert all("split_count" not in f for f in logistic.feature_importances["all_features"])
    assert all("split_count" in f for f in boosted.feature_importances["all_features"])

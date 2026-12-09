"""The old names kept in app.ml.ltr_model (decision E2) still work on the committed model.

The committed ltr_model.joblib pickles its extractor as app.ml.ltr_model.LTRFeatureExtractor, so that name must
resolve until the next artifact rebuild. Every kept name is called here on the committed model, loaded through
load_verified (PriorityRanker.load checks the registry hash), and must give the scores stored in the catalog.
"""

import numpy as np
import pandas as pd

from app.artifacts import resolve_active_artifact
from app.config import resolve_artifacts_dir
from app.ml import ltr_model
from app.ml.ltr_model import PriorityRanker
from app.ml.ranker_features import RankerFeatureExtractor

KEPT = ("ExoSignalLTRModel", "LTRFeatureExtractor", "ExoSignalClassifierRanker")


def _catalog() -> pd.DataFrame:
    artifact = resolve_active_artifact(resolve_artifacts_dir(), require=("planets.parquet",))
    return pd.read_parquet(artifact.file("planets.parquet"))


def test_the_kept_names_are_the_current_classes() -> None:
    assert {name: getattr(ltr_model, name) for name in KEPT} == {
        "ExoSignalLTRModel": PriorityRanker,
        "LTRFeatureExtractor": RankerFeatureExtractor,
        "ExoSignalClassifierRanker": PriorityRanker,
    }


def test_every_kept_name_loads_the_committed_model_with_identical_scores() -> None:
    catalog = _catalog()
    stored = catalog["in_sample_priority_score"].to_numpy(dtype=float)
    reference = PriorityRanker.load().predict_raw_scores(catalog) * 100.0
    np.testing.assert_allclose(reference, stored, rtol=0, atol=1e-9)
    for name in ("ExoSignalLTRModel", "ExoSignalClassifierRanker"):
        model = getattr(ltr_model, name).load()
        assert isinstance(model.feature_extractor, ltr_model.LTRFeatureExtractor)
        np.testing.assert_array_equal(model.predict_raw_scores(catalog) * 100.0, reference)
        extractor = ltr_model.LTRFeatureExtractor(feature_variant=model.feature_variant)
        assert extractor.feature_names == model.feature_extractor.feature_names

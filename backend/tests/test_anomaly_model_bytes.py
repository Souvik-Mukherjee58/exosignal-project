"""Saving the same fitted anomaly model gives the same bytes, and clearing unset memory changes no score
(docs/design/d5-pipeline-crash-safety.md). SYNTHETIC TEST DATA: random numbers from a fixed seed."""

import hashlib
from pathlib import Path

import numpy as np
import pytest
from sklearn.ensemble import IsolationForest

from app.ml.anomaly_detection import _clear_uninitialised_tree_memory

X = np.random.default_rng(0).normal(size=(300, 5))


def _nodes(forest: IsolationForest) -> bytes:
    return b"".join(e.tree_.__getstate__()["nodes"].tobytes() for e in forest.estimators_)


def test_two_equal_forests_have_equal_nodes_once_cleared() -> None:
    forests = [IsolationForest(n_estimators=50, random_state=42).fit(X) for _ in range(2)]
    for forest in forests:
        _clear_uninitialised_tree_memory(forest)
    first, second = (hashlib.sha256(_nodes(forest)).hexdigest() for forest in forests)
    assert first == second


def test_clearing_changes_no_score() -> None:
    forest = IsolationForest(n_estimators=50, random_state=42).fit(X)
    probe = np.random.default_rng(1).normal(scale=3, size=(1000, 5))
    before = forest.score_samples(probe)
    _clear_uninitialised_tree_memory(forest)
    assert np.array_equal(before, forest.score_samples(probe))


def test_the_cleared_flag_is_never_read_because_missing_values_are_rejected() -> None:
    """If a scikit-learn upgrade makes IsolationForest accept NaN, the flag matters and must not be cleared."""
    forest = IsolationForest(n_estimators=5, random_state=42).fit(X)
    with pytest.raises(ValueError, match="NaN"):
        forest.score_samples(np.full((1, 5), np.nan))


def test_the_pipeline_module_that_saves_the_model_clears_it() -> None:
    source = Path(__file__).resolve().parents[1] / "app" / "ml" / "anomaly_detection.py"
    save = source.read_text(encoding="utf-8").split("def save_model")[1].split("def ")[0]
    assert save.index("_clear_uninitialised_tree_memory") < save.index("joblib.dump")

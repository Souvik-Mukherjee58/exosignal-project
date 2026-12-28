"""A response never mixes two artifact versions, even while the served version is being swapped
(docs/design/d4-request-path.md).

Two versions that differ in the catalog's scores and in the model are served in turn while other threads send
requests. Every response must equal, field for field, what one of the versions alone answers, and its ETag must
name that same version.

SYNTHETIC TEST DATA: v2 is a copy of the committed version whose model has scaled coefficients and whose scores are
recomputed with that model. Both live in a temporary directory; the committed artifact is only read.
"""

import hashlib
import json
import shutil
import threading
from pathlib import Path
from typing import Any, Dict, Iterator, List, Tuple

import joblib
import pandas as pd
import pytest
from committed_hashes import hash_of_committed_file
from fastapi.testclient import TestClient

from app.artifacts import POINTER_FILE
from app.config import settings
from app.main import app
from app.ml.explainability import SHAPExplainer
from app.ml.ltr_model import PriorityRanker
from app.services.query_engine import CatalogQueryEngine

REPEATS = 20
COMMITTED = settings.BASE_DIR / "artifacts"


def _make_v2(version_dir: Path) -> None:
    """Give a copied version another model, and the scores that model computes, so it is a valid version."""
    model_path = version_dir / "ltr_model.joblib"
    ranker = PriorityRanker.load(model_path, expected_sha256=hash_of_committed_file(model_path))
    ranker.model.coef_ = ranker.model.coef_ * 0.5
    bundle = {
        name: getattr(ranker, name)
        for name in ("model", "model_type", "feature_extractor", "hyperparameters", "training_metadata")
    }
    joblib.dump({**bundle, "feature_importances": ranker.feature_importances}, model_path)
    catalog = pd.read_parquet(version_dir / "planets.parquet")
    scores = pd.Series(ranker.predict_priority_scores(catalog), index=catalog.index)
    for column in ("in_sample_priority_score", "priority_score", "ml_priority_score"):
        catalog[column] = scores.where(catalog[column].notna())
    catalog.to_parquet(version_dir / "planets.parquet", index=False)
    entry = json.loads((version_dir / "registry_entry.json").read_text(encoding="utf-8"))
    entry["artifacts"]["model"]["sha256"] = hashlib.sha256(model_path.read_bytes()).hexdigest()
    (version_dir / "registry_entry.json").write_text(json.dumps(entry), encoding="utf-8")


def _paths() -> List[str]:
    catalog = pd.read_parquet(COMMITTED / (COMMITTED / POINTER_FILE).read_text().strip() / "planets.parquet")
    a, b = catalog.sort_values("priority_rank")["planet_name"].head(2)
    return [
        "/api/v1/planets?limit=20",
        f"/api/v1/planets/{a}",
        f"/api/v1/explain/{a}",
        f"/api/v1/planets/compare-explain?planet_a={a}&planet_b={b}",
        "/api/v1/recommendations?limit=5",
        "/api/v1/top-targets?limit=5",
    ]


class Swapper:
    def __init__(self, client: TestClient, artifacts: Path) -> None:
        self.client, self.artifacts, self.paths = client, artifacts, _paths()
        self.expected: Dict[str, Dict[str, Any]] = {}
        for version in ("v2", "v1"):
            self.serve(version)
            self.expected[version] = {path: client.get(path).json() for path in self.paths}

    def serve(self, version: str) -> None:
        (self.artifacts / POINTER_FILE).write_text(version, encoding="utf-8")
        assert CatalogQueryEngine.reload_instance().active_version == version


@pytest.fixture(scope="module")
def swapper(tmp_path_factory) -> Iterator[Swapper]:
    artifacts = tmp_path_factory.mktemp("swap") / "artifacts"
    committed = (COMMITTED / POINTER_FILE).read_text(encoding="utf-8").strip()
    for version in ("v1", "v2"):
        shutil.copytree(COMMITTED / committed, artifacts / version)
    _make_v2(artifacts / "v2")
    (artifacts / POINTER_FILE).write_text("v1", encoding="utf-8")
    limit = getattr(app.state, "rate_limit_per_minute", None)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(settings, "ARTIFACTS_DIR", artifacts)
        patch.setattr(CatalogQueryEngine, "_instance", None)
        for name in ("_instance", "_unavailable", "_previous"):
            patch.setattr(SHAPExplainer, name, None, raising=False)
        app.state.rate_limit_per_minute = 0
        with TestClient(app, raise_server_exceptions=False) as client:
            yield Swapper(client, artifacts)
    app.state.rate_limit_per_minute = limit


def test_the_two_versions_answer_every_path_differently(swapper: Swapper) -> None:
    """Otherwise the swap test could not see a mix."""
    for path in swapper.paths:
        assert swapper.expected["v1"][path] != swapper.expected["v2"][path], path


@pytest.mark.parametrize("repeat", range(REPEATS))
def test_requests_during_a_swap_see_exactly_one_version(swapper: Swapper, repeat: int) -> None:
    new = "v2" if CatalogQueryEngine.get_instance().active_version == "v1" else "v1"
    seen: List[Tuple[str, int, str, Any]] = []
    stop = threading.Event()

    def ask(offset: int) -> None:
        i = offset
        while not stop.is_set():
            path = swapper.paths[i % len(swapper.paths)]
            response = swapper.client.get(path)
            seen.append((path, response.status_code, response.headers.get("etag", ""), response.json()))
            i += 1

    threads = [threading.Thread(target=ask, args=(offset,)) for offset in range(len(swapper.paths))]
    for thread in threads:
        thread.start()
    swapper.serve(new)
    after = {path: swapper.client.get(path).json() for path in swapper.paths}
    stop.set()
    for thread in threads:
        thread.join(timeout=60)

    assert after == swapper.expected[new]  # once the swap is done, only the new version answers
    assert seen
    for path, status, etag, body in seen:
        assert status == 200, (path, body)
        versions = [v for v in ("v1", "v2") if body == swapper.expected[v][path]]
        assert len(versions) == 1, f"{path} mixes the two versions"
        assert etag.startswith(f'W/"{versions[0]}-'), f"{path}: body of {versions[0]}, ETag {etag}"


def test_requests_are_answered_while_a_new_version_loads(swapper: Swapper, monkeypatch) -> None:
    """Loading takes a while; it must not hold the lock that every request needs."""
    loading, release = threading.Event(), threading.Event()
    original = CatalogQueryEngine._init_engine

    def slow_init(self: CatalogQueryEngine) -> None:
        loading.set()
        assert release.wait(30)
        original(self)

    monkeypatch.setattr(CatalogQueryEngine, "_init_engine", slow_init)
    reload = threading.Thread(target=CatalogQueryEngine.reload_instance)
    reload.start()
    try:
        assert loading.wait(30)
        answered = threading.Event()
        reader = threading.Thread(target=lambda: (CatalogQueryEngine.get_instance(), answered.set()))
        reader.start()
        assert answered.wait(5), "get_instance waited for the reload"
    finally:
        release.set()
        reload.join(timeout=30)
        reader.join(timeout=30)

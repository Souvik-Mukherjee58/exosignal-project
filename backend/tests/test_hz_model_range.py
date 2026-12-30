"""No habitable-zone status, edge or score comes from outside the fitted range, 2600-7200 K (docs/design/hz-kopparapu-2014.md)."""

import json
import shutil
from pathlib import Path
from typing import Any, Dict, Iterator, List

import numpy as np
import pandas as pd
import pyarrow.parquet as pq
import pytest
from fastapi.testclient import TestClient
from hypothesis import given, settings
from hypothesis import strategies as st

from app import habitable_zone as hz
from app.catalog_schema import conform_catalog
from app.config import settings as app_settings
from app.main import app
from app.ml.explainability import SHAPExplainer, format_plain_english_reason
from app.ml.ranker_features import RankerFeatureExtractor
from app.pipeline_outputs import write_precomputed
from app.scoring.priority_scorer import TargetPriorityScorer
from app.services.feature_engineering import FeatureEngineering
from app.services.query_engine import CatalogQueryEngine

COMMITTED = app_settings.BASE_DIR / "artifacts"
VERSION = (COMMITTED / "active_version.txt").read_text(encoding="utf-8").strip()
NEW = "Outside model range"
POSITIONS = {"Inside HZ", "Near HZ", "Outside HZ"}


def classify(teff: Any, lum: Any = 1.0, sma: Any = 1.2) -> Dict[str, Any]:
    frame = pd.DataFrame(
        {"stellar_effective_temperature": [teff], "stellar_luminosity": [lum], "semi_major_axis": [sma]}
    )
    row: Dict[str, Any] = FeatureEngineering().add_habitable_zone(frame).iloc[0].to_dict()
    return row


# ── the boundary ───────────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "teff, inside", [(2599.0, False), (2600.0, True), (5780.0, True), (7200.0, True), (7201.0, False)]
)
def test_both_ends_of_the_range_are_included(teff: float, inside: bool) -> None:
    row = classify(teff)
    assert (row["hz_status"] in POSITIONS) is inside
    assert (row["hz_status"] == NEW) is not inside
    assert bool(row["hz_data_available"]) is inside
    assert bool(hz.edges_au(teff, 1.0)) is inside
    for column in ("hz_inner_edge", "hz_outer_edge", "insolation_flux"):
        assert np.isfinite(row[column]) == inside, column


@pytest.mark.parametrize("teff", [np.nan, None, "unknown"])
def test_a_missing_temperature_is_still_insufficient_data(teff: Any) -> None:
    row = classify(teff)
    assert row["hz_status"] == "Insufficient data"
    assert not row["hz_data_available"]


@pytest.mark.parametrize("missing", [{"lum": np.nan}, {"sma": np.nan}, {"lum": 0.0}])
def test_the_temperature_decides_before_other_missing_values(missing: Dict[str, float]) -> None:
    assert classify(2566.0, **missing)["hz_status"] == NEW
    assert classify(5780.0, **missing)["hz_status"] == "Insufficient data"


values = st.one_of(st.just(np.nan), st.floats(-10.0, 1e5), st.floats(2590.0, 2610.0), st.floats(7190.0, 7210.0))


@settings(derandomize=True, max_examples=300, deadline=None, database=None)
@given(stars=st.lists(st.tuples(values, values, values), min_size=1, max_size=20))
def test_a_position_exists_only_inside_the_range(stars: List[Any]) -> None:
    teff, lum, sma = (np.array(c, dtype=float) for c in zip(*stars))
    frame = pd.DataFrame(
        {"stellar_effective_temperature": teff, "stellar_luminosity": lum, "semi_major_axis": sma},
    )
    out = FeatureEngineering().add_habitable_zone(frame)
    in_range = (teff >= 2600.0) & (teff <= 7200.0)
    status = out["hz_status"]
    assert set(status) <= set(hz.HZ_STATUSES)
    assert not status[~in_range].isin(POSITIONS).any()
    assert (status[np.isfinite(teff) & ~in_range] == NEW).all()
    assert (status[np.isnan(teff)] == "Insufficient data").all()
    assert not (status[in_range] == NEW).any()
    assert out.loc[~in_range, ["hz_inner_edge", "hz_outer_edge"]].isna().all(axis=None)
    assert all(hz.edges_au(t, 1.0) == {} for t in teff[~in_range])


# ── scores: exactly as a missing status ────────────────────────────────────────────────────────────────────────


def planet(status: Any) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "planet_name": ["SYN-1 b"],
            "hz_status": [status],
            "earth_similarity": [0.8],
            "planet_radius": [1.1],
            "planet_mass": [1.2],
            "stellar_effective_temperature": [2566.0],
        }
    )


@pytest.mark.parametrize("unknown", ["Insufficient data", None])
def test_the_ranking_feature_and_the_target_score_treat_it_as_missing(unknown: Any) -> None:
    extract = RankerFeatureExtractor()._extract_raw_features
    pd.testing.assert_frame_equal(extract(planet(NEW)), extract(planet(unknown)))
    assert extract(planet(NEW))["hz_proximity_score"].tolist() == [0.30]
    score = TargetPriorityScorer().score
    columns = ["planetary_relevance", "target_priority_score"]
    pd.testing.assert_frame_equal(score(planet(NEW))[columns], score(planet(unknown))[columns])


@pytest.mark.parametrize("value, near", [("1.00 HZ score", True), ("0.65 HZ score", True), ("0.30 HZ score", False)])
def test_an_unknown_position_is_never_explained_as_in_or_near_the_zone(value: str, near: bool) -> None:
    text = format_plain_english_reason("hz_proximity_score", "Habitable Zone Proximity", value)
    assert ("within or near" in text) is near
    assert ("not known" in text) is not near


# ── catalog and API ────────────────────────────────────────────────────────────────────────────────────────────


@pytest.fixture(scope="module")
def served(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Any]:
    """The app serving a copy of the committed version in which stars outside the range have the new status.

    Only planets without a position today are relabelled: both statuses score alike, so the copied model still fits.
    """
    catalog = pq.read_table(COMMITTED / VERSION / "planets.parquet").to_pandas()
    teff = catalog["stellar_effective_temperature"]
    changed = teff.notna() & ~teff.between(2600, 7200) & (catalog["hz_status"] == "Insufficient data")
    if not changed.any():  # a rebuilt catalog already has the new status
        changed = catalog["hz_status"] == NEW
    catalog.loc[changed, "hz_status"] = NEW
    artifacts: Path = tmp_path_factory.mktemp("range") / "artifacts"
    shutil.copytree(COMMITTED / VERSION, artifacts / VERSION)
    (artifacts / "active_version.txt").write_text(VERSION, encoding="utf-8")
    catalog.to_parquet(artifacts / VERSION / "planets.parquet", index=False)
    write_precomputed(artifacts / VERSION, catalog)
    limit = getattr(app.state, "rate_limit_per_minute", None)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(app_settings, "ARTIFACTS_DIR", artifacts)
        patch.setattr(CatalogQueryEngine, "_instance", None)
        for name in ("_instance", "_unavailable", "_previous"):
            patch.setattr(SHAPExplainer, name, None)
        app.state.rate_limit_per_minute = 0
        with TestClient(app) as client:
            yield client, artifacts / VERSION, set(catalog.loc[changed, "planet_name"])
    app.state.rate_limit_per_minute = limit


def test_the_catalog_schema_accepts_the_status(served: Any) -> None:
    _, version_dir, names = served
    table = conform_catalog(pq.read_table(version_dir / "planets.parquet"), VERSION)
    assert table.column("hz_status").to_pylist().count(NEW) == len(names) > 0


@pytest.mark.parametrize("spelling", [NEW, "outside model range", " OUTSIDE MODEL RANGE "])
def test_the_api_filter_accepts_the_status(served: Any, spelling: str) -> None:
    client, _, names = served
    rows = client.get("/api/v1/planets", params={"hz_status": spelling, "limit": 500}).json()
    assert {r["planet_name"] for r in rows} == names
    assert {r["hz_status"] for r in rows} == {NEW}


def test_detail_calculator_and_counts_report_the_status(served: Any) -> None:
    client, version_dir, names = served
    name = sorted(names)[0]
    assert client.get(f"/api/v1/planets/{name}").json()["hz_status"] == NEW
    zone = client.get(f"/api/v1/dashboard/habitable-zone/{name}").json()
    assert zone["hz_status"] == NEW and zone["edges_au"] is None
    assert client.get("/api/v1/analysis").json()["hz_distribution"][NEW] == len(names)
    stats = json.loads((version_dir / "precomputed_stats.json").read_text(encoding="utf-8"))
    assert stats["hz_distribution"][NEW] == len(names)

"""Stars outside the fitted range, 2600-7200 K: a status only if extrapolating does not change it, and always flagged.

The rule and its limits: docs/design/hz-kopparapu-2014.md. `reference` is a second, scalar implementation of it.
"""

import json
import shutil
from pathlib import Path
from typing import Any, Dict, Iterator, List, Tuple

import numpy as np
import pandas as pd
import pyarrow.parquet as pq
import pytest
from fastapi.testclient import TestClient
from hypothesis import given, settings
from hypothesis import strategies as st

from app import habitable_zone as hz
from app.api.mappers import _row_to_planet_response
from app.catalog_schema import conform_catalog
from app.config import settings as app_settings
from app.main import app
from app.ml.explainability import SHAPExplainer, format_plain_english_reason
from app.ml.ranker_features import RankerFeatureExtractor
from app.pipeline_outputs import write_precomputed
from app.scoring.priority_scorer import TargetPriorityScorer
from app.services.catalog_dashboard import _flag
from app.services.feature_engineering import FeatureEngineering
from app.services.query_engine import CatalogQueryEngine

COMMITTED = app_settings.BASE_DIR / "artifacts"
VERSION = (COMMITTED / "active_version.txt").read_text(encoding="utf-8").strip()
NEW = "Outside model range"
POSITIONS = {"Inside HZ", "Near HZ", "Outside HZ"}
TRAPPIST_1 = {"teff": 2566.0, "lum": 5.530062e-4}  # catalog v1_2026-10-29


def classify(teff: Any, lum: Any = 1.0, sma: Any = 1.2) -> Dict[str, Any]:
    frame = pd.DataFrame(
        {"stellar_effective_temperature": [teff], "stellar_luminosity": [lum], "semi_major_axis": [sma]}
    )
    row: Dict[str, Any] = FeatureEngineering().add_habitable_zone(frame).iloc[0].to_dict()
    return row


def at_temperature(teff: float, lum: float, sma: float) -> str:
    """The status the polynomial gives at `teff`, whatever its range."""
    if not all(np.isfinite(v) and v > 0 for v in (lum, sma)):
        return "Insufficient data"
    fluxes = {edge: float(flux[0]) for edge, flux in hz.effective_fluxes(np.array([teff])).items()}
    if min(fluxes.values()) <= 0:
        return "Insufficient data"
    edge = {name: float(np.sqrt(lum / flux)) for name, flux in fluxes.items()}
    if edge["runaway_greenhouse"] <= sma <= edge["maximum_greenhouse"]:
        return "Inside HZ"
    return "Near HZ" if edge["recent_venus"] <= sma <= edge["early_mars"] else "Outside HZ"


def reference(teff: float, lum: float, sma: float) -> Tuple[str, bool]:
    if not np.isfinite(teff):
        return "Insufficient data", False
    own = at_temperature(teff, lum, sma)
    if 2600.0 <= teff <= 7200.0:
        return own, False
    return (own if own == at_temperature(2600.0 if teff < 2600.0 else 7200.0, lum, sma) else NEW), True


# ── the boundary ───────────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "teff, inside", [(2599.0, False), (2600.0, True), (5780.0, True), (7200.0, True), (7201.0, False)]
)
def test_both_ends_of_the_range_are_included(teff: float, inside: bool) -> None:
    row = classify(teff)
    assert row["hz_status"] == "Inside HZ"  # 1.2 AU at 1 solar luminosity: far from every edge at these temperatures
    assert bool(row["hz_extrapolated"]) is not inside
    assert bool(row["hz_data_available"])
    assert bool(hz.edges_au(teff, 1.0)) is inside
    for column in ("hz_inner_edge", "hz_outer_edge", "insolation_flux"):  # only the status is extrapolated
        assert np.isfinite(row[column]) == inside, column


@pytest.mark.parametrize("teff, nearest", [(2566.0, 2600.0), (2599.0, 2600.0), (7201.0, 7200.0), (8000.0, 7200.0)])
@pytest.mark.parametrize("edge", sorted(hz.COEFFICIENTS))
def test_an_orbit_between_the_two_positions_of_an_edge_is_outside_the_model_range(
    teff: float, nearest: float, edge: str
) -> None:
    own, near = (float(np.sqrt(1.0 / hz.effective_fluxes(np.array([t]))[edge][0])) for t in (teff, nearest))
    between, gap = (own + near) / 2, abs(own - near)
    row = classify(teff, sma=between)
    assert (row["hz_status"], bool(row["hz_extrapolated"]), bool(row["hz_data_available"])) == (NEW, True, False)
    for sma in (between - gap, between + gap):  # just beyond both: they agree
        row = classify(teff, sma=sma)
        assert row["hz_status"] == at_temperature(nearest, 1.0, sma) != NEW
        assert bool(row["hz_extrapolated"])


@pytest.mark.parametrize(
    "orbit, status",
    [
        (0.01154, "Outside HZ"),
        (0.02227, "Near HZ"),
        (0.02925, "Inside HZ"),
        (0.04683, "Inside HZ"),
        (0.06189, "Outside HZ"),
    ],
    ids=["b", "d", "e", "g", "h"],
)
def test_trappist_1_keeps_its_statuses_flagged(orbit: float, status: str) -> None:
    row = classify(**TRAPPIST_1, sma=orbit)
    assert (row["hz_status"], bool(row["hz_extrapolated"])) == (status, True)


def test_where_the_fit_breaks_down_there_is_no_status() -> None:
    """At 27730 K the polynomial gives a negative flux, so there is nothing to agree with the position at 7200 K."""
    assert at_temperature(27730.0, 22.9, 0.006) == "Insufficient data"
    assert at_temperature(7200.0, 22.9, 0.006) == "Outside HZ"
    row = classify(27730.0, 22.9, 0.006)
    assert (row["hz_status"], bool(row["hz_extrapolated"])) == (NEW, True)


@pytest.mark.parametrize("teff", [np.nan, None, "unknown"])
def test_a_missing_temperature_is_still_insufficient_data(teff: Any) -> None:
    row = classify(teff)
    assert row["hz_status"] == "Insufficient data"
    assert not row["hz_extrapolated"] and not row["hz_data_available"]


@pytest.mark.parametrize("missing", [{"lum": np.nan}, {"sma": np.nan}, {"lum": 0.0}])
@pytest.mark.parametrize("teff, outside", [(2566.0, True), (5780.0, False), (30000.0, True)])
def test_a_missing_luminosity_or_orbit_is_insufficient_data(
    teff: float, outside: bool, missing: Dict[str, float]
) -> None:
    row = classify(teff, **missing)
    assert row["hz_status"] == "Insufficient data" and not row["hz_data_available"]
    assert bool(row["hz_extrapolated"]) is outside  # it says where the star is, not that there is a position


values = st.one_of(st.just(np.nan), st.floats(-10.0, 1e5))
temperatures = st.one_of(values, st.floats(2000.0, 9000.0), st.floats(2590.0, 2610.0), st.floats(7190.0, 7210.0))
orbits = st.one_of(values, st.floats(0.3, 3.0))  # with a luminosity near 1, around the edges
luminosities = st.one_of(values, st.floats(0.5, 2.0))
star_lists = st.lists(st.tuples(temperatures, luminosities, orbits), min_size=1, max_size=20)


def classified(stars: List[Any]) -> Tuple[np.ndarray, pd.DataFrame]:
    teff, lum, sma = (np.array(c, dtype=float) for c in zip(*stars))
    frame = pd.DataFrame(
        {"stellar_effective_temperature": teff, "stellar_luminosity": lum, "semi_major_axis": sma},
    )
    return teff, FeatureEngineering().add_habitable_zone(frame)


@settings(derandomize=True, max_examples=300, deadline=None, database=None)
@given(stars=star_lists)
def test_every_status_and_flag_follows_the_rule(stars: List[Any]) -> None:
    teff, out = classified(stars)
    assert list(zip(out["hz_status"], out["hz_extrapolated"].map(bool))) == [reference(*star) for star in stars]
    in_range = (teff >= 2600.0) & (teff <= 7200.0)
    assert out.loc[~in_range, ["hz_inner_edge", "hz_outer_edge", "insolation_flux"]].isna().all(axis=None)
    assert all(hz.edges_au(t, 1.0) == {} for t in teff[~in_range])


@settings(derandomize=True, max_examples=300, deadline=None, database=None)
@given(stars=st.lists(st.tuples(st.floats(2600.0, 7200.0), luminosities, orbits), min_size=1, max_size=20))
def test_inside_the_range_the_rule_changes_nothing(stars: List[Any]) -> None:
    _, out = classified(stars)
    assert out["hz_status"].tolist() == [at_temperature(*star) for star in stars]
    assert not out["hz_extrapolated"].any() and not (out["hz_status"] == NEW).any()


# ── scores: a missing value, but never better than Outside HZ ──────────────────────────────────────────────────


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


def test_the_score_of_each_status() -> None:
    assert hz.STATUS_SCORES == {
        "Inside HZ": 1.0,
        "Near HZ": 0.65,
        "Outside HZ": 0.15,
        "Outside model range": 0.15,  # min(missing, Outside HZ)
        "Insufficient data": 0.30,
    }
    assert set(hz.STATUS_SCORES) == set(hz.HZ_STATUSES)


@pytest.mark.parametrize("status", [*hz.HZ_STATUSES, None])
def test_the_ranking_feature_and_the_target_score_use_that_score(status: Any) -> None:
    score = hz.STATUS_SCORES.get(status, hz.MISSING_SCORE)
    assert RankerFeatureExtractor()._extract_raw_features(planet(status))["hz_proximity_score"].tolist() == [score]
    relevance = TargetPriorityScorer().calculate_planetary_relevance(planet(status))["planetary_relevance"]
    size = np.exp(-0.5 * ((1.1 - 1.1) / 0.5) ** 2)
    assert relevance.tolist() == pytest.approx([0.4 * 0.8 + 0.4 * score + 0.2 * size])


def test_an_extrapolated_status_scores_like_any_other() -> None:
    frames = [planet("Inside HZ").assign(hz_extrapolated=flag) for flag in (False, True)]
    extract, score = RankerFeatureExtractor()._extract_raw_features, TargetPriorityScorer().score
    pd.testing.assert_frame_equal(extract(frames[0]), extract(frames[1]))
    assert score(frames[0])["target_priority_score"].equals(score(frames[1])["target_priority_score"])


maybe = st.one_of(st.just(np.nan), st.floats(0.0, 1.0))
columns = {
    "earth_similarity": maybe,
    "planet_radius": st.one_of(st.just(np.nan), st.floats(0.1, 30.0)),
    "planet_mass": st.one_of(st.just(np.nan), st.floats(0.1, 5000.0)),
    "stellar_effective_temperature": st.floats(400.0, 60000.0),
    "stellar_radius": st.one_of(st.just(np.nan), st.floats(0.01, 50.0)),
    "observational_accessibility": maybe,
    "data_quality": maybe,
    "anomaly_score": maybe,
}


@settings(derandomize=True, max_examples=300, deadline=None, database=None)
@given(record=st.fixed_dictionaries(columns))
def test_outside_model_range_never_scores_above_outside_hz(record: Dict[str, float]) -> None:
    def scored(status: str) -> Tuple[float, pd.DataFrame]:
        frame = pd.DataFrame([{"planet_name": "SYN-1 b", "hz_status": status, **record}])
        target = float(TargetPriorityScorer().score(frame)["target_priority_score"].iloc[0])
        return target, RankerFeatureExtractor()._extract_raw_features(frame)

    (target, features), (target_out, features_out) = scored(NEW), scored("Outside HZ")
    assert target <= target_out
    pd.testing.assert_frame_equal(features, features_out)  # the model gets the same input, so it gives the same score


@pytest.mark.parametrize(
    "value, says",
    [("1.00", "within or near"), ("0.65", "within or near"), ("0.30", "is not known"), ("0.15", "cannot place it")],
)
def test_only_a_position_in_or_near_the_zone_is_explained_as_one(value: str, says: str) -> None:
    text = format_plain_english_reason("hz_proximity_score", "Habitable Zone Proximity", f"{value} HZ score")
    assert [s for s in ("within or near", "is not known", "cannot place it") if s in text] == [says]


# ── catalog and API ────────────────────────────────────────────────────────────────────────────────────────────


@pytest.fixture(scope="module")
def served(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Any]:
    """The app serving a copy of the committed version with the statuses and flags that the rule gives outside the range.

    Scores are left as they are: this copy tests what the schema, the API and the counts do with the values.
    """
    catalog = pq.read_table(COMMITTED / VERSION / "planets.parquet").to_pandas()
    names = ["stellar_effective_temperature", "stellar_luminosity", "semi_major_axis"]
    status, flag = hz.classify(*(catalog[n].to_numpy(dtype=float) for n in names))
    catalog["hz_status"] = np.where(flag, status, catalog["hz_status"])
    catalog["hz_extrapolated"] = flag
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
            yield client, artifacts / VERSION, set(catalog.loc[catalog["hz_status"] == NEW, "planet_name"])
    app.state.rate_limit_per_minute = limit


def test_the_catalog_schema_accepts_the_status_and_the_flag(served: Any) -> None:
    _, version_dir, names = served
    table = conform_catalog(pq.read_table(version_dir / "planets.parquet"), VERSION)
    flags = pd.Series(table.column("hz_extrapolated").to_pylist())
    teff = pd.Series(table.column("stellar_effective_temperature").to_pylist(), dtype=float)
    assert flags.tolist() == (teff.notna() & ~teff.between(2600, 7200)).tolist() and flags.sum() == 80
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


@pytest.mark.parametrize("planet_name, flag", [("TRAPPIST-1 e", True), ("TOI-700 d", False)])
def test_every_response_with_a_status_has_the_flag(served: Any, planet_name: str, flag: bool) -> None:
    client, _, _ = served
    listed = client.get("/api/v1/planets", params={"q": planet_name, "limit": 500}).json()
    detail = client.get(f"/api/v1/planets/{planet_name}").json()
    zone = client.get(f"/api/v1/dashboard/habitable-zone/{planet_name}").json()
    rows = [next(r for r in listed if r["planet_name"] == planet_name), detail, zone]
    assert [(r["hz_status"], r["hz_extrapolated"]) for r in rows] == [("Inside HZ", flag)] * 3
    assert (zone["edges_au"] is None) is flag  # the status is extrapolated, the edges are not


def test_recommendations_have_the_flag(served: Any) -> None:
    client, _, _ = served
    rows = client.get("/api/v1/recommendations", params={"exclude_observed": False, "limit": 50}).json()
    assert rows and {type(r["hz_extrapolated"]) for r in rows} == {bool}


@pytest.mark.parametrize(
    "value, expected", [(True, True), (np.False_, False), (None, None), (np.nan, None), (pd.NA, None)]
)
def test_a_flag_the_artifact_does_not_record_is_null(value: Any, expected: Any) -> None:
    assert _row_to_planet_response({"planet_name": "SYN-1 b", "hz_extrapolated": value}).hz_extrapolated is expected
    assert _flag(value) is expected  # the habitable-zone calculator

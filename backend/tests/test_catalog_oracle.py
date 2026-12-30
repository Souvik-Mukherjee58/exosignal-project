"""Every catalog listing equals a pandas oracle over the same Parquet file (docs/design/d4-request-path.md).

The oracle filters, sorts and slices the served planets.parquet with plain pandas, from the documented meaning of each
parameter, never from the engine's SQL. For any combination of filters, sort and page: the same rows with the same
values, in the same order, and pages that add up to the oracle's total.
"""

import math
from typing import Any, Dict, Iterator, List, Optional

import pandas as pd
import pytest
from fastapi.testclient import TestClient
from hypothesis import given, settings
from hypothesis import strategies as st

from app.main import app
from app.services.catalog_sql import _LISTING_COLUMNS
from app.services.query_engine import CatalogQueryEngine

PROPERTY = settings(derandomize=True, max_examples=300, deadline=None, database=None)
HTTP_PROPERTY = settings(derandomize=True, max_examples=100, deadline=None, database=None)


@pytest.fixture(scope="module")
def engine() -> CatalogQueryEngine:
    return CatalogQueryEngine.get_instance()


@pytest.fixture(scope="module")
def parquet(engine: CatalogQueryEngine) -> pd.DataFrame:
    catalog = pd.read_parquet(engine.parquet_path)
    # optional columns that this version does not have are served as nulls (docs/adr/0011)
    return catalog.reindex(columns=[*catalog.columns, *(c for c in _LISTING_COLUMNS if c not in catalog.columns)])


@pytest.fixture(scope="module")
def client() -> Iterator[TestClient]:
    before = getattr(app.state, "rate_limit_per_minute", None)
    app.state.rate_limit_per_minute = 0  # hundreds of examples a minute: the limiter is not what is tested
    with TestClient(app) as test_client:
        yield test_client
    app.state.rate_limit_per_minute = before


SIZE_CLASSES = {  # keyword in the parameter -> the classes it means; the first match wins
    "terrestrial": {"terrestrial"},
    "rocky": {"terrestrial"},
    "small": {"small sub-neptune"},
    "large": {"large sub-neptune"},
    "giant": {"sub-jovian / gas giant"},
    "jovian": {"sub-jovian / gas giant"},
}


def _name_matches(name: str, wanted: str) -> bool:
    """A literal, case-insensitive substring; hyphens and spaces are interchangeable or may be left out."""
    name, wanted = name.lower(), wanted.strip().lower()
    spaced, compact = wanted.replace("-", " ").strip(), wanted.replace("-", "").replace(" ", "")
    return (
        wanted in name
        or (spaced != "" and spaced in name.replace("-", " "))
        or (compact != "" and compact in name.replace("-", "").replace(" ", ""))
    )


def oracle(
    catalog: pd.DataFrame,
    *,
    min_priority: float = 0.0,
    max_priority: float = 100.0,
    q: Optional[str] = None,
    hz_status: Optional[str] = None,
    sort_by: str = "priority",
    eligible_only: bool = False,
    exclude_observed: bool = False,
    size_class: Optional[str] = None,
) -> pd.DataFrame:
    """All matching planets, in order (no page cut)."""
    heuristic = sort_by == "heuristic"
    score = catalog["target_priority_score" if heuristic else "priority_score"]
    keep = pd.Series(True, index=catalog.index)
    narrowed = min_priority > 0.0 or max_priority < 100.0
    if heuristic or narrowed:
        keep &= (score >= min_priority) & (score <= max_priority)
    if eligible_only or (narrowed and not heuristic):  # a model score of an ineligible planet means nothing
        keep &= catalog["eligible_for_transmission"].eq(True)
    if exclude_observed:
        keep &= ~catalog["already_observed_jwst"].eq(True)
    if hz_status and hz_status.strip():
        keep &= catalog["hz_status"].str.lower().eq(hz_status.strip().lower())
    if size_class and size_class.strip():
        wanted, classes = size_class.strip().lower(), catalog["kempton_size_class"].str.lower()
        named = next((names for word, names in SIZE_CLASSES.items() if word in wanted), None)
        keep &= classes.isin(named) if named else classes.map(lambda c: wanted in c).astype(bool)
    if q and q.strip():
        keep &= catalog["planet_name"].map(lambda name: _name_matches(name, q)).astype(bool)
    rows = catalog[keep]
    by, ascending = ("target_priority_score", False) if heuristic else ("priority_rank", True)
    return rows.sort_values([by, "planet_name"], ascending=[ascending, True], na_position="last", kind="stable")


def _plain(value: Any) -> Any:
    return None if value is None or (not isinstance(value, str) and pd.isna(value)) else value


def assert_same_rows(rows: List[Dict[str, Any]], expected: pd.DataFrame) -> None:
    assert [r["planet_name"] for r in rows] == expected["planet_name"].tolist()
    for row, wanted in zip(rows, expected[list(_LISTING_COLUMNS)].to_dict(orient="records")):
        assert {k: _plain(v) for k, v in row.items()} == {k: _plain(v) for k, v in wanted.items()}


names = st.one_of(
    st.sampled_from(["", " ", "-", "- -", "%", "_", "'", "toi", "TOI-700", "toi 700 d", "k218", "Kepler-1", "b", "é"]),
    st.text(alphabet="abcehijklnoprstw0123456789 -", min_size=1, max_size=6),
    st.text(max_size=8),
)
score_ranges = st.one_of(
    st.just((0.0, 100.0)),  # half the examples: only an unrestricted range lists the unranked planets, which tie
    st.tuples(
        st.sampled_from([0.0, 0.5, 20.0, 50.0]) | st.floats(0.0, 100.0),
        st.sampled_from([100.0, 99.99, 80.0]) | st.floats(0.0, 100.0),
    ),
)
filters = st.builds(
    lambda scores, rest: {"min_priority": scores[0], "max_priority": scores[1], **rest},
    score_ranges,
    st.fixed_dictionaries(
        {
            "q": st.none() | names,
            "hz_status": st.none()
            | st.sampled_from(
                ["", "Inside HZ", " near hz ", "OUTSIDE HZ", "outside model range", "Insufficient data", "no such"]
            ),
            "sort_by": st.sampled_from(["priority", "heuristic", "ml"]),
        }
    ),
)
engine_filters = st.fixed_dictionaries(
    {
        "eligible_only": st.booleans(),
        "exclude_observed": st.booleans(),
        "size_class": st.sampled_from(
            [None, "", "terrestrial", "Rocky", "small_sub_neptune", "large_sub_neptune", "gas_giant", "jovian"]
            + ["unknown", "neptune", "%", "no such"]
        ),
    }
)
limits = st.sampled_from([1, 2, 25, 499, 500]) | st.integers(1, 500)
offsets = st.sampled_from([0, 1, 100, 6450, 6451, 1_000_000]) | st.integers(0, 7000)


@PROPERTY
@given(query=filters, more=engine_filters, limit=limits, offset=offsets)
def test_any_page_equals_the_oracle(engine, parquet, query, more, limit, offset) -> None:
    expected = oracle(parquet, **query, **more)
    rows = engine.query_planets(limit=limit, offset=offset, **query, **more)
    assert_same_rows(rows, expected.iloc[offset : offset + limit])


@settings(PROPERTY, max_examples=60)
@given(query=filters, more=engine_filters, limit=st.integers(200, 500))
def test_the_pages_add_up_to_the_oracles_total(engine, parquet, query, more, limit) -> None:
    expected = oracle(parquet, **query, **more)["planet_name"].tolist()
    got: List[str] = []
    for page in range(math.ceil(len(expected) / limit) + 1):  # one page past the end, which must be empty
        got += [r["planet_name"] for r in engine.query_planets(limit=limit, offset=page * limit, **query, **more)]
    assert got == expected


@HTTP_PROPERTY
@given(query=filters, limit=limits, offset=offsets)
def test_the_planets_endpoint_returns_the_oracles_page(client, parquet, query, limit, offset) -> None:
    params = {k: v for k, v in {**query, "limit": limit, "offset": offset}.items() if v is not None}
    response = client.get("/api/v1/planets", params=params)
    if query["min_priority"] > query["max_priority"]:
        assert response.status_code == 400
        return
    assert response.status_code == 200, response.text
    expected = oracle(parquet, **query).iloc[offset : offset + limit]
    assert [p["planet_name"] for p in response.json()] == expected["planet_name"].tolist()


@HTTP_PROPERTY
@given(
    limit=st.integers(1, 100),
    offset=offsets,
    exclude_observed=st.booleans(),
    size_class=st.sampled_from([None, "terrestrial", "small_sub_neptune", "large_sub_neptune", "gas_giant"]),
)
def test_recommendations_return_the_oracles_page(client, parquet, limit, offset, exclude_observed, size_class) -> None:
    params = {"limit": limit, "offset": offset, "exclude_observed": exclude_observed}
    response = client.get(
        "/api/v1/recommendations", params={**params, **({"size_class": size_class} if size_class else {})}
    )
    assert response.status_code == 200, response.text
    expected = oracle(parquet, eligible_only=True, exclude_observed=exclude_observed, size_class=size_class)
    page = expected.iloc[offset : offset + limit]
    assert [p["planet_name"] for p in response.json()] == page["planet_name"].tolist()
    ranks = [p["rank"] for p in response.json()]
    assert ranks == sorted(set(ranks))  # one scale: strictly increasing down the page

"""The served catalog matches one declared schema, checked once when it loads (docs/adr/0011).

Every test catalog is SYNTHETIC TEST DATA derived in memory or in tmp_path from the committed planets.parquet (the
engine needs a real catalog): one column dropped, one value changed, one type changed. The committed artifact itself
is only read.
"""

import logging
import re
import shutil
from pathlib import Path
from typing import Any, Iterator, List

import duckdb
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from fastapi.testclient import TestClient

from app.api import mappers
from app.catalog_schema import (
    CATALOG_SCHEMA,
    DUPLICATE_GROUPS,
    OPTIONAL_COLUMNS,
    REQUIRED_COLUMNS,
    CatalogSchemaError,
    conform_catalog,
)
from app.config import settings as app_settings
from app.main import app
from app.ml.explainability import SHAPExplainer
from app.services.query_engine import CatalogQueryEngine

BACKEND = Path(__file__).resolve().parent.parent
COMMITTED = BACKEND / "artifacts"
VERSION = (COMMITTED / "active_version.txt").read_text(encoding="utf-8").strip()
SERVED = COMMITTED / VERSION / "planets.parquet"
ABSOLUTE_PATH = re.compile(r"[A-Za-z]:[\\/]|/(?:app|home|tmp|Users|var|private)/")


@pytest.fixture(scope="module")
def committed() -> pa.Table:
    return pq.read_table(SERVED)


def _replace(table: pa.Table, name: str, values: Any) -> pa.Table:
    index = table.schema.get_field_index(name)
    return table.set_column(index, name, pa.array(values, type=table.schema.field(name).type, from_pandas=True))


def _no_path_in(message: str, tmp_path: Path) -> None:
    assert str(tmp_path) not in message and not ABSOLUTE_PATH.search(message), message


# ── 1. the committed catalog conforms, unchanged ───────────────────────────────────────────────────────────────


def test_the_committed_catalog_conforms_unchanged(committed: pa.Table) -> None:
    conformed = conform_catalog(committed, VERSION)
    assert conformed.schema.equals(CATALOG_SCHEMA)  # names, order, types and nullability
    for name in committed.column_names:
        assert conformed.column(name).equals(committed.column(name)), name
    for name in set(OPTIONAL_COLUMNS) - set(committed.column_names):
        assert conformed.column(name).null_count == conformed.num_rows


def test_the_schema_declares_the_measured_columns_and_types(committed: pa.Table) -> None:
    required = [name for name in committed.column_names if name not in OPTIONAL_COLUMNS]
    assert CATALOG_SCHEMA.names[: len(required)] == required
    for field in committed.schema:
        assert CATALOG_SCHEMA.field(field.name).type == field.type, field.name
    assert set(REQUIRED_COLUMNS) == set(required)
    assert set(CATALOG_SCHEMA.names) == set(REQUIRED_COLUMNS) | set(OPTIONAL_COLUMNS)
    assert [f.name for f in CATALOG_SCHEMA if not f.nullable] == ["planet_name"]
    assert CATALOG_SCHEMA.field("mass_source").type == pa.string()
    assert CATALOG_SCHEMA.field("mass_is_estimated").type == pa.bool_()
    assert CATALOG_SCHEMA.field("hz_extrapolated").type == pa.bool_()


# ── 3. duplicate groups: equal loads, any difference refuses, a missing twin refuses ──────────────────────────


def _row_where_all_present(table: pa.Table, group: Any) -> int:
    frame = table.select(list(group)).to_pandas()
    return int(frame.notna().all(axis=1).to_numpy().nonzero()[0][0])


@pytest.mark.parametrize("group", DUPLICATE_GROUPS, ids=["/".join(g) for g in DUPLICATE_GROUPS])
@pytest.mark.parametrize("change", ["value", "null"])
def test_a_duplicate_group_that_disagrees_on_one_row_is_refused(committed: pa.Table, group: Any, change: str) -> None:
    last = group[-1]
    values = committed.column(last).to_pandas().copy()  # to_pandas can return a read-only view
    row = _row_where_all_present(committed, group)
    if change == "null":
        values = values.astype(object)
        values.iloc[row] = None
    elif pd.api.types.is_bool_dtype(values):
        values.iloc[row] = not values.iloc[row]
    else:
        values.iloc[row] = values.iloc[row] + 1.0
    with pytest.raises(CatalogSchemaError) as caught:
        conform_catalog(_replace(committed, last, values), "v_test")
    assert str(caught.value) == (
        f"Artifact v_test: the duplicate columns {list(group)} differ on 1 row(s); they must hold the same values"
    )


def test_a_difference_within_the_tolerance_is_accepted(committed: pa.Table) -> None:
    values = committed.column("ml_priority_score").to_pandas()
    values = values * (1.0 + 1e-12)  # far inside rtol=1e-9
    conform_catalog(_replace(committed, "ml_priority_score", values), "v_test")


@pytest.mark.parametrize("missing", [name for group in DUPLICATE_GROUPS for name in group])
def test_a_missing_twin_is_refused_like_any_required_column(committed: pa.Table, missing: str) -> None:
    with pytest.raises(CatalogSchemaError) as caught:
        conform_catalog(committed.drop_columns([missing]), "v_test")
    assert str(caught.value) == f"Artifact v_test lacks required columns ['{missing}']: rebuild it"


# ── 4. a required column missing: startup refuses ──────────────────────────────────────────────────────────────


@pytest.fixture
def isolated(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(CatalogQueryEngine, "_instance", None)
    monkeypatch.setattr(SHAPExplainer, "_instance", None)
    monkeypatch.setattr(SHAPExplainer, "_unavailable", None)
    yield
    leftover = CatalogQueryEngine._instance
    if leftover is not None and leftover.conn is not None:
        leftover.close()


def _artifacts_with(tmp_path: Path, table: pa.Table) -> Path:
    """A copy of the committed artifacts directory whose catalog is `table`."""
    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    shutil.copytree(COMMITTED / VERSION, artifacts / VERSION)
    (artifacts / "active_version.txt").write_text(VERSION, encoding="utf-8")
    pq.write_table(table, artifacts / VERSION / "planets.parquet")
    return artifacts


@pytest.mark.parametrize("dropped", ["kempton_size_class", "eligible_for_transmission", "in_sample_priority_score"])
def test_the_app_refuses_to_start_without_a_required_column(
    committed: pa.Table,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    isolated: None,
    dropped: str,
) -> None:
    monkeypatch.setattr(app_settings, "ARTIFACTS_DIR", _artifacts_with(tmp_path, committed.drop_columns([dropped])))
    with caplog.at_level(logging.ERROR, logger="app.main"):
        with pytest.raises(CatalogSchemaError) as caught:
            with TestClient(app):
                pytest.fail("the app started")
    assert str(caught.value) == f"Artifact {VERSION} lacks required columns ['{dropped}']: rebuild it"
    _no_path_in(str(caught.value), tmp_path)
    assert any("Refusing to start" in r.getMessage() and dropped in r.getMessage() for r in caplog.records)


# ── 5. a wrong type refuses ────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("column,to", [("priority_score", pa.string()), ("already_observed_jwst", pa.int64())])
def test_a_column_of_the_wrong_type_is_refused(committed: pa.Table, column: str, to: pa.DataType) -> None:
    table = committed.set_column(committed.schema.get_field_index(column), column, committed.column(column).cast(to))
    expected = CATALOG_SCHEMA.field(column).type
    with pytest.raises(CatalogSchemaError) as caught:
        conform_catalog(table, "v_test")
    assert str(caught.value) == f"Artifact v_test: column '{column}' has type {to}, expected {expected}"


def test_a_score_stored_as_text_stops_the_engine(committed: pa.Table, tmp_path: Path) -> None:
    table = committed.set_column(
        committed.schema.get_field_index("priority_score"),
        "priority_score",
        committed.column("priority_score").cast(pa.string()),
    )
    with pytest.raises(CatalogSchemaError, match="'priority_score' has type string, expected double"):
        CatalogQueryEngine(artifacts_dir=str(_artifacts_with(tmp_path, table)))


def test_a_column_the_schema_does_not_declare_is_refused(committed: pa.Table) -> None:
    extra = committed.append_column("unexpected_column", pa.array([0.0] * committed.num_rows))
    with pytest.raises(CatalogSchemaError) as caught:
        conform_catalog(extra, "v_test")
    assert str(caught.value) == "Artifact v_test has columns the catalog schema does not declare: ['unexpected_column']"


# ── 7. planet_name is non-null and unique ──────────────────────────────────────────────────────────────────────


def test_a_null_planet_name_is_refused(committed: pa.Table) -> None:
    names = committed.column("planet_name").to_pandas().astype(object)
    names.iloc[3] = None
    with pytest.raises(CatalogSchemaError) as caught:
        conform_catalog(_replace(committed, "planet_name", names), "v_test")
    assert str(caught.value) == "Artifact v_test: planet_name is empty on 1 row(s); every planet needs a name"


def test_a_duplicated_planet_name_is_refused(committed: pa.Table) -> None:
    names = committed.column("planet_name").to_pandas().copy()
    names.iloc[1] = names.iloc[0]
    with pytest.raises(CatalogSchemaError) as caught:
        conform_catalog(_replace(committed, "planet_name", names), "v_test")
    assert (
        str(caught.value) == f"Artifact v_test: planet_name is not unique: {[names.iloc[0]]} appear(s) more than once"
    )


# ── optional mass provenance: typed all-null columns that reach the response as None ──────────────────────────


def test_null_mass_provenance_reaches_the_response_as_none(isolated: None) -> None:
    engine = CatalogQueryEngine.get_instance()
    row = engine.get_planet_by_name("TOI-700 d")
    assert row is not None and "mass_is_estimated" in row and "mass_source" in row
    detail = mappers._row_to_planet_detail_response(row)
    assert detail.mass_is_estimated is None and detail.mass_source is None
    listed = [mappers._row_to_planet_response(r) for r in engine.query_planets(limit=5)]
    assert all(r.mass_is_estimated is None and r.mass_source is None for r in listed)
    with TestClient(app) as client:
        body = client.get("/api/v1/planets/TOI-700%20d").json()
    assert body["mass_is_estimated"] is None and body["mass_source"] is None


@pytest.mark.parametrize(
    "value,expected", [(True, True), (False, False), (None, None), (float("nan"), None), (pd.NA, None)]
)
def test_mass_is_estimated_is_true_false_or_none(value: Any, expected: Any) -> None:
    assert mappers._mass_is_estimated(pd.Series({"mass_is_estimated": value})) is expected


# ── one name per duplicate group in the mappers ────────────────────────────────────────────────────────────────


def test_the_mappers_read_one_canonical_name_per_duplicate_group() -> None:
    """A row whose twins disagree (SYNTHETIC: the schema refuses such a catalog) shows which name is read."""
    row = {
        "planet_name": "SYN-1 b",
        "eligible_for_transmission": True,
        "priority_score": 10.0,
        "ml_priority_score": 99.0,
        "priority_rank": 3.0,
        "ml_rank": 7.0,
        "oof_ml_rank": 3.0,
        "target_priority_score": 20.0,
        "heuristic_habitability_score": 88.0,
        "already_observed_jwst": True,
        "is_jwst_target": False,
    }
    response = mappers._row_to_planet_response(row)
    assert (response.priority_score, response.ml_priority_score) == (10.0, 10.0)
    assert (response.priority_rank, response.ml_rank) == (3, 3)
    assert (response.target_priority_score, response.heuristic_habitability_score) == (20.0, 20.0)
    assert (response.already_observed_jwst, response.is_jwst_target) == (True, True)


# ── the one documented two-column rule: the rank a recommendation shows ────────────────────────────────────────


@pytest.mark.parametrize(
    "row,expected",
    [
        ({"unobserved_rank": 4.0, "priority_rank": 9.0}, 4),  # an unobserved planet: its rank among unobserved ones
        ({"unobserved_rank": float("nan"), "priority_rank": 9.0}, 9),  # an observed one: its rank among all eligible
        ({"unobserved_rank": None, "priority_rank": None}, None),
    ],
)
def test_the_recommendation_rank_rule(row: Any, expected: Any) -> None:
    assert mappers.rank_for_response(row) == expected


# ── the DuckDB table has the types read_parquet gives ──────────────────────────────────────────────────────────


def test_the_engine_table_has_the_column_types_read_parquet_gives(isolated: None) -> None:
    engine = CatalogQueryEngine.get_instance()
    raw = duckdb.connect()
    raw.execute(f"CREATE TABLE planets AS SELECT * FROM read_parquet('{SERVED.as_posix()}')")
    expected: List[Any] = raw.execute("DESCRIBE planets").fetchall()
    described = {r[0]: r[1] for r in engine.get_cursor().execute("DESCRIBE planets").fetchall()}
    assert [(name, described.get(name)) for name, typ, *_ in expected] == [(name, typ) for name, typ, *_ in expected]
    required = [name for name, *_ in expected if name not in OPTIONAL_COLUMNS]
    assert list(described)[: len(required)] == required  # same order
    assert {k: v for k, v in described.items() if k in OPTIONAL_COLUMNS} == {
        "mass_source": "VARCHAR",
        "mass_is_estimated": "BOOLEAN",
        "hz_extrapolated": "BOOLEAN",
    }

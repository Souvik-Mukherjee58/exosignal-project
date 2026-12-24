"""The discovery-dashboard endpoints agree with the served catalog and with the habitable-zone build."""

from collections import Counter

import duckdb
import numpy as np
import pytest
from fastapi.testclient import TestClient

from app.habitable_zone import edges_au, effective_fluxes
from app.main import app
from app.services.catalog_dashboard import PLANET_TYPE_SQL, PLANET_TYPES
from app.services.query_engine import CatalogQueryEngine


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as test_client:
        yield test_client


def _scalar(sql: str):
    return CatalogQueryEngine.get_instance().get_cursor().execute(sql).fetchone()[0]


def test_summary_counts_add_up_to_the_catalog(client):
    body = client.get("/api/v1/dashboard/summary").json()
    total = _scalar("SELECT COUNT(*) FROM planets")
    assert body["total_planets"] == total
    assert [t["type"] for t in body["planet_types"]] == list(PLANET_TYPES)
    assert sum(t["count"] for t in body["planet_types"]) == total
    with_method = _scalar("SELECT COUNT(*) FROM planets WHERE discovery_method IS NOT NULL")
    assert sum(m["count"] for m in body["methods"]) == with_method
    counts = [m["count"] for m in body["methods"]]
    assert counts == sorted(counts, reverse=True)


def test_spotlight_is_the_latest_discovery_year(client):
    body = client.get("/api/v1/dashboard/summary").json()
    assert body["latest_year"] == _scalar("SELECT max(discovery_year) FROM planets")
    assert body["spotlight"], "the latest year has at least one planet"
    assert {p["discovery_year"] for p in body["spotlight"]} == {body["latest_year"]}
    names = [p["planet_name"] for p in body["spotlight"]]
    assert names == sorted(names)


def test_census_holds_every_planet_with_mass_and_period(client):
    body = client.get("/api/v1/dashboard/census").json()
    assert body["fields"] == ["planet_name", "orbital_period", "planet_mass", "discovery_method", "discovery_year"]
    assert len(body["points"]) == _scalar("SELECT COUNT(*) FROM planets WHERE orbital_period > 0 AND planet_mass > 0")
    assert all(p[1] > 0 and p[2] > 0 for p in body["points"])
    assert body["first_year"] <= body["last_year"]


def test_host_stars_are_one_row_per_host(client):
    body = client.get("/api/v1/dashboard/host-stars").json()
    hosts = [s[0] for s in body["stars"]]
    assert len(hosts) == len(set(hosts))
    assert all(s[1] > 0 and s[2] > 0 and s[4] >= 1 for s in body["stars"])


def test_habitable_zone_matches_the_stored_conservative_edges(client):
    name, inner, outer = (
        CatalogQueryEngine.get_instance()
        .get_cursor()
        .execute(
            "SELECT planet_name, hz_inner_edge, hz_outer_edge FROM planets "
            "WHERE hz_status = 'Inside HZ' ORDER BY planet_name LIMIT 1"
        )
        .fetchone()
    )
    body = client.get(f"/api/v1/dashboard/habitable-zone/{name}").json()
    assert body["hz_status"] == "Inside HZ"
    edges = body["edges_au"]
    assert np.isclose(edges["runaway_greenhouse"], inner) and np.isclose(edges["maximum_greenhouse"], outer)
    assert edges["recent_venus"] < edges["runaway_greenhouse"] < edges["maximum_greenhouse"] < edges["early_mars"]
    assert edges["runaway_greenhouse"] <= body["semi_major_axis"] <= edges["maximum_greenhouse"]


def test_habitable_zone_unknown_planet_is_404(client):
    assert client.get("/api/v1/dashboard/habitable-zone/No Such Planet").status_code == 404


def test_edges_are_empty_outside_the_fit():
    assert edges_au(1000.0, 1.0) == {}
    assert edges_au(5780.0, 0.0) == {}
    sun = edges_au(5780.0, 1.0)
    assert 0.9 < sun["runaway_greenhouse"] < 1.0 < sun["maximum_greenhouse"] < 1.8


def _expected_type(radius, mass):
    """The documented size classes, written independently of the SQL: radius first, then mass, else Unknown."""
    names = ("Terrestrial", "Super Earth", "Neptune-like")
    for value, bounds in ((radius, (1.25, 2.0, 6.0)), (mass, (2.0, 10.0, 50.0))):
        if value is not None and value > 0:
            return next((name for name, bound in zip(names, bounds) if value < bound), "Gas Giant")
    return "Unknown"


@pytest.mark.parametrize(
    "radius, mass, expected",
    [
        (1.0, None, "Terrestrial"),
        (1.25, None, "Super Earth"),
        (2.0, None, "Neptune-like"),
        (6.0, 1.0, "Gas Giant"),  # radius wins over mass
        (None, 1.99, "Terrestrial"),
        (None, 2.0, "Super Earth"),
        (None, 10.0, "Neptune-like"),
        (None, 50.0, "Gas Giant"),
        (0.0, 5.0, "Super Earth"),  # a non-positive radius is not a radius
        (None, None, "Unknown"),
        (0.0, 0.0, "Unknown"),
        (-1.0, None, "Unknown"),
    ],
)
def test_planet_type_thresholds(radius, mass, expected):
    cursor = duckdb.connect()
    cursor.execute("CREATE TABLE planets (planet_radius DOUBLE, planet_mass DOUBLE)")
    cursor.execute("INSERT INTO planets VALUES (?, ?)", [radius, mass])
    assert cursor.execute(f"SELECT {PLANET_TYPE_SQL} FROM planets").fetchone()[0] == expected


def test_planet_type_counts_match_an_independent_classification(client):
    cursor = CatalogQueryEngine.get_instance().get_cursor()
    rows = cursor.execute("SELECT planet_radius, planet_mass FROM planets").fetchall()
    expected = Counter(_expected_type(r, m) for r, m in rows)
    body = client.get("/api/v1/dashboard/summary").json()
    served = {t["type"]: t["count"] for t in body["planet_types"]}
    assert served == {t: expected.get(t, 0) for t in PLANET_TYPES}
    unknown = sum(1 for r, m in rows if not (r is not None and r > 0) and not (m is not None and m > 0))
    assert expected["Unknown"] == unknown


def test_edges_equal_the_catalog_build_for_every_planet():
    rows = (
        CatalogQueryEngine.get_instance()
        .get_cursor()
        .execute(
            "SELECT stellar_effective_temperature, stellar_luminosity, hz_inner_edge, hz_outer_edge "
            "FROM planets WHERE hz_inner_edge IS NOT NULL"
        )
        .fetchall()
    )
    assert rows
    teff, lum, inner, outer = (np.array(c, dtype=float) for c in zip(*rows))
    fluxes = effective_fluxes(teff)
    assert np.allclose(np.sqrt(lum / fluxes["runaway_greenhouse"]), inner, rtol=1e-9)
    assert np.allclose(np.sqrt(lum / fluxes["maximum_greenhouse"]), outer, rtol=1e-9)

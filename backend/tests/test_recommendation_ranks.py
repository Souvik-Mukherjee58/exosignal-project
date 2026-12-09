"""Recommendation ranks are on one scale per request (decision D1, option A; docs/adr/0011 known defect).

exclude_observed=true (the default): each planet's rank among unobserved eligible planets, as before.
exclude_observed=false: each planet's rank among all eligible planets, so ranks never repeat.
"""

from fastapi.testclient import TestClient

from app.main import app


def _ranks(query: str) -> list:
    with TestClient(app) as client:
        response = client.get(f"/api/v1/recommendations?{query}")
    assert response.status_code == 200
    return [row["rank"] for row in response.json()]


def test_ranks_including_observed_planets_are_unique_and_increasing() -> None:
    ranks = _ranks("exclude_observed=false&limit=100")
    assert len(ranks) == 100
    assert len(set(ranks)) == len(ranks)  # measured before the fix: 80 distinct ranks in 100 rows
    assert ranks == sorted(ranks)


def test_the_default_ranks_are_the_unobserved_ranks_one_to_n() -> None:
    assert _ranks("limit=25") == list(range(1, 26))

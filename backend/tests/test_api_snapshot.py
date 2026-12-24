"""The API's observable surface is pinned by fixtures generated from the app itself.

Covers the route table, the OpenAPI paths and schemas (with the benchmark endpoint on and off) and golden responses
for a representative set of requests. A refactor that moves code must leave all of it unchanged. After a deliberate
API change, regenerate with `python scripts/regenerate_api_snapshots.py --confirm` and review the diff; these tests
never write the fixtures.
"""

import json
from typing import Any, Dict

import pytest
from api_snapshot import (
    BENCHMARK_PATH,
    GOLDEN_FIXTURE,
    OPENAPI_FIXTURE,
    ROUTES_FIXTURE,
    differences,
    golden_responses,
    surface_in_fresh_interpreter,
    without_benchmark,
)
from fastapi.testclient import TestClient

from app.main import app


def _load(path: Any) -> Dict[str, Any]:
    data: Dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    assert data["_note"].startswith("SYNTHETIC TEST DATA")
    return data


@pytest.fixture(scope="module")
def expected_surface() -> Dict[str, Any]:
    """The committed snapshot, which was generated with the benchmark endpoint enabled."""
    openapi = _load(OPENAPI_FIXTURE)
    return {"routes": _load(ROUTES_FIXTURE)["routes"], "paths": openapi["paths"], "components": openapi["components"]}


@pytest.fixture(scope="module")
def enabled_surface() -> Dict[str, Any]:
    return surface_in_fresh_interpreter(benchmark_enabled=True)


@pytest.fixture(scope="module")
def disabled_surface() -> Dict[str, Any]:
    return surface_in_fresh_interpreter(benchmark_enabled=False)


def _route_key(route: Dict[str, Any]) -> Any:
    return (route["path"], route["method"])


def test_routes_are_unchanged_with_the_benchmark_enabled(enabled_surface, expected_surface):
    """Same paths, methods, endpoint functions, response models and status codes (order is checked separately)."""
    assert sorted(enabled_surface["routes"], key=_route_key) == sorted(expected_surface["routes"], key=_route_key)


def test_routes_are_unchanged_with_the_benchmark_disabled(disabled_surface, expected_surface):
    assert sorted(disabled_surface["routes"], key=_route_key) == sorted(
        without_benchmark(expected_surface)["routes"], key=_route_key
    )
    assert all(r["path"] != BENCHMARK_PATH for r in disabled_surface["routes"])


def test_the_benchmark_route_is_the_only_difference_when_it_is_disabled(enabled_surface, disabled_surface):
    assert without_benchmark(enabled_surface) == disabled_surface


def test_route_order_keeps_what_matters_for_matching(enabled_surface):
    """/planets/compare-explain is registered before /planets/{planet_name}, and both explain paths exist."""
    paths = [r["path"] for r in enabled_surface["routes"]]
    assert paths.index("/api/v1/planets/compare-explain") < paths.index("/api/v1/planets/{planet_name}")
    assert "/api/v1/planets/{planet_name}/explain" in paths
    assert "/api/v1/explain/{planet_name}" in paths


def test_openapi_paths_are_unchanged_with_the_benchmark_enabled(enabled_surface, expected_surface):
    assert enabled_surface["paths"] == expected_surface["paths"]


def test_openapi_paths_are_unchanged_with_the_benchmark_disabled(disabled_surface, expected_surface):
    assert disabled_surface["paths"] == without_benchmark(expected_surface)["paths"]


def test_openapi_schemas_are_unchanged(enabled_surface, disabled_surface, expected_surface):
    assert enabled_surface["components"] == expected_surface["components"]
    assert disabled_surface["components"] == expected_surface["components"]


GOLDEN = _load(GOLDEN_FIXTURE)["responses"]


@pytest.fixture(scope="module")
def live_responses() -> Dict[str, Any]:
    with TestClient(app) as client:
        return golden_responses(client)


@pytest.mark.parametrize("name", sorted(GOLDEN))
def test_response_is_unchanged(name, live_responses):
    assert differences(live_responses[name], GOLDEN[name]) == []


# The tolerance exists for platform float noise only; it must still catch every real change. (An int/float type
# change is not distinguished here: declared types are pinned by the OpenAPI schema snapshot.)
def test_float_noise_is_tolerated():
    assert differences({"a": [0.0, 1.1444346698431647]}, {"a": [1.7763568394002505e-15, 1.1444346698431638]}) == []


@pytest.mark.parametrize(
    "live, golden",
    [
        ({"score": 77.7}, {"score": 77.8}),  # a real change in a score
        ({"score": 0.0}, {"score": 0.001}),
        ({"a": 1}, {"a": 2}),  # integers are exact
        ({"a": True}, {"a": 1}),
        ({"a": "x"}, {"a": "y"}),
        ({"a": [1, 2]}, {"a": [1, 2, 3]}),
        ({"a": 1}, {"a": 1, "b": 2}),  # a missing key
        ({"a": None}, {"a": 0.0}),
    ],
)
def test_real_changes_are_still_caught(live, golden):
    assert differences(live, golden) != []


def test_the_goldens_include_an_error_of_each_kind():
    assert {GOLDEN["unknown_planet_404"]["status"], GOLDEN["ineligible_planet_explain_422"]["status"]} == {404, 422}


# The split groups routes by router module, so the registration order differs from the single-file original. This is
# the intended new order; the snapshot fixture still holds the original one.
SPLIT_ORDER = [
    "/api/v1/planets/compare-explain",
    "/api/v1/explain/{planet_name}",
    "/api/v1/planets/{planet_name}/explain",
    "/api/v1/planets",
    "/api/v1/planets/{planet_name}",
    "/api/v1/top-targets",
    "/api/v1/validation/known-targets",
    "/api/v1/recommendations",
    "/api/v1/analysis",
    "/api/v1/anomaly-pca",
    "/api/v1/evaluation/benchmark",
    "/api/v1/methodology/weights",
    "/api/v1/dashboard/summary",
    "/api/v1/dashboard/census",
    "/api/v1/dashboard/host-stars",
    "/api/v1/dashboard/habitable-zone/{planet_name}",
    BENCHMARK_PATH,
    "/api/v1/models/ltr/info",
    "/api/v1/models/ltr/feature-importance",
    "/api/v1/models/registry/versions",
    "/api/v1/models/registry/active",
    "/api/v1/models/registry/validate/{version}",
    "/api/v1/models/registry/compare",
]


def test_registration_order_is_the_documented_one(enabled_surface, disabled_surface):
    assert [r["path"] for r in enabled_surface["routes"]] == SPLIT_ORDER
    assert [r["path"] for r in disabled_surface["routes"]] == [p for p in SPLIT_ORDER if p != BENCHMARK_PATH]

"""The rate limiter's counters at /metrics (docs/design/d1-rate-limiting.md, Observability; decision D1-Q2).

The counters are the answering worker's own (scope "per_worker"); aggregation across workers is D3's.
"""

import os

from fastapi.testclient import TestClient

from app.main import app
from app.rate_limit_middleware import CHECK_SECONDS_BUCKETS


def _rate_limit_metrics(client: TestClient) -> dict:
    response = client.get("/metrics")
    assert response.status_code == 200
    return response.json()["subsystems"]["rate_limit"]


def test_metrics_report_this_workers_counters_and_check_durations() -> None:
    before = getattr(app.state, "rate_limit_per_minute", None)
    app.state.rate_limit_per_minute = 2
    try:
        with TestClient(app) as client:
            start = _rate_limit_metrics(client)
            codes = [client.get("/").status_code for _ in range(4)]
            end = _rate_limit_metrics(client)
    finally:
        app.state.rate_limit_per_minute = before
    assert codes.count(429) >= 2
    assert end["scope"] == "per_worker"
    assert end["store"] == "sqlite"  # the default (docs/adr/0015)
    assert end["worker_pid"] == os.getpid()
    assert end["allowed"] - start["allowed"] == codes.count(200)
    assert end["rejected"] - start["rejected"] == codes.count(429)
    assert end["fallback_checks"] == start["fallback_checks"]
    assert set(end["check_seconds"]) == {"buckets", "count", "sum"}
    assert [b["le"] for b in end["check_seconds"]["buckets"]] == [*CHECK_SECONDS_BUCKETS, "+Inf"]
    assert end["check_seconds"]["count"] - start["check_seconds"]["count"] == 4
    counts = [b["count"] for b in end["check_seconds"]["buckets"]]
    assert counts == sorted(counts) and counts[-1] == end["check_seconds"]["count"]  # cumulative


def test_the_buckets_cover_the_measured_range() -> None:
    # M2: p50 0.03 ms, p95 0.1 ms, the longest single check 133 ms (4 processes), busy timeout 0.25 s.
    assert CHECK_SECONDS_BUCKETS == (0.0001, 0.001, 0.01, 0.1, 0.25, 1.0)

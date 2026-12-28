"""Every named log event and every counter an alert reads fires when the thing happens (docs/runbooks/observability.md).

Each test makes the real failure happen: a corrupt file, a locked database, a refused promotion. Every registry here is
a copy of the committed version in tmp_path.
"""

import json
import logging
import shutil
import sqlite3
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, Iterator, List

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.artifacts import ArtifactResolutionError
from app.config import settings
from app.events import Event, log_event
from app.integrity import ArtifactIntegrityError
from app.log_context import JSONFormatter
from app.main import app
from app.ml.explainability import SHAPExplainer
from app.ml.model_registry import ModelRegistry, RegistryConflict
from app.probes import metrics
from app.rate_limit_middleware import RateLimitingMiddleware, redis_store_factory, sqlite_store_factory
from app.services.query_engine import CatalogQueryEngine
from tests.redis_server import redis_server

BACKEND = Path(__file__).resolve().parents[1]
RUNBOOK = BACKEND.parent / "docs" / "runbooks" / "observability.md"
COMMITTED = BACKEND / "artifacts"
V1, V2 = "v_events_1", "v_events_2"


@pytest.fixture
def events(caplog: pytest.LogCaptureFixture) -> Any:
    caplog.set_level(logging.INFO)

    def fired() -> List[str]:
        return [r.event for r in caplog.records if hasattr(r, "event")]

    return fired


# --- Rate limiting ----------------------------------------------------------


def _limited(limit: int, store: Path, busy_timeout: float = 0.05) -> TestClient:
    limited = FastAPI()
    limited.add_middleware(
        RateLimitingMiddleware, requests_per_minute=limit, store_factory=sqlite_store_factory(store, busy_timeout)
    )
    limited.get("/x")(lambda: {"ok": True})
    limited.get("/metrics", response_model=None)(metrics)
    return TestClient(limited)


def _rate_limit(client: TestClient) -> Dict[str, Any]:
    return dict(client.get("/metrics").json()["subsystems"]["rate_limit"])


def test_a_429_moves_the_rejected_counter_and_leaves_a_request_log_line(caplog, monkeypatch) -> None:
    monkeypatch.setattr(app.state, "rate_limit_per_minute", 1, raising=False)
    caplog.set_level(logging.INFO, logger="exosignal.http")
    with TestClient(app) as client:
        before = _rate_limit(client)["rejected"]
        codes = [client.get("/").status_code for _ in range(3)]
        after = _rate_limit(client)["rejected"]
    assert 429 in codes
    assert after - before == codes.count(429)
    assert [getattr(r, "status_code", None) for r in caplog.records].count(429) == codes.count(429)


def test_a_locked_store_counts_and_logs_the_fallback(tmp_path: Path, events) -> None:
    client = _limited(5, tmp_path / "limit.sqlite3")
    assert client.get("/x").status_code == 200
    blocker = sqlite3.connect(tmp_path / "limit.sqlite3", isolation_level=None)
    blocker.execute("BEGIN IMMEDIATE")
    try:
        assert client.get("/x").status_code == 200
    finally:
        blocker.execute("ROLLBACK")
        blocker.close()
    assert _rate_limit(client)["fallback_checks"] == 1
    assert _rate_limit(client)["store_errors"] == {"locked": 1}
    assert events() == [Event.RATE_LIMIT_STORE_FALLBACK]


def test_a_corrupt_store_counts_and_logs_the_recovery(tmp_path: Path, events) -> None:
    (tmp_path / "limit.sqlite3").write_bytes(b"SYNTHETIC TEST DATA: not a database" * 100)
    client = _limited(5, tmp_path / "limit.sqlite3")
    assert _rate_limit(client)["store_recreated"] == 0
    assert client.get("/x").status_code == 200
    assert _rate_limit(client)["store_recreated"] == 1
    assert events() == [Event.RATE_LIMIT_STORE_RECREATED]


def test_redis_going_away_and_coming_back_are_logged_and_reported(tmp_path: Path, events) -> None:
    """A real Redis, stopped and started again."""
    limited = FastAPI()
    with redis_server() as server:
        factory = redis_store_factory(server.url, 0.25, sqlite_store_factory(tmp_path / "limit.sqlite3", 0.25))
        limited.add_middleware(RateLimitingMiddleware, 1000, store_factory=factory, store_name="redis")
        limited.get("/x")(lambda: {"ok": True})
        limited.get("/metrics", response_model=None)(metrics)
        client = TestClient(limited)

        def ask_until(available: int) -> Dict[str, Any]:
            deadline = time.monotonic() + 30
            while True:
                assert client.get("/x").status_code == 200
                reported = dict(_rate_limit(client)["redis"])
                if reported["available"] == available:
                    return reported
                assert time.monotonic() < deadline
                time.sleep(0.1)

        ask_until(1)
        before = events()
        server.kill()
        try:
            down = ask_until(0)
            assert events() == [*before, Event.RATE_LIMIT_REDIS_DOWN]
            assert down["fallback_checks"] >= 1 and sum(down["errors"].values()) >= 1
        finally:
            server.start()
        ask_until(1)
        assert events() == [*before, Event.RATE_LIMIT_REDIS_DOWN, Event.RATE_LIMIT_REDIS_UP]
    runbook = RUNBOOK.read_text(encoding="utf-8")
    assert [key for key in down if f"`rate_limit.redis.{key}`" not in runbook] == []


# --- Promotion and rollback -------------------------------------------------


@pytest.fixture
def registry(tmp_path: Path) -> ModelRegistry:
    """Two copies of the committed version, registered; V1 is active."""
    artifacts = tmp_path / "artifacts"
    committed = COMMITTED / (COMMITTED / "active_version.txt").read_text(encoding="utf-8").strip()
    for version in (V1, V2):
        shutil.copytree(committed, artifacts / version, ignore=shutil.ignore_patterns("registry_entry.json"))
    (artifacts / "active_version.txt").write_text(V1, encoding="utf-8")
    registry = ModelRegistry(artifacts_dir=str(artifacts))
    for version in (V1, V2):
        files = [str(artifacts / version / name) for name in ("ltr_model.joblib", "planets.parquet")]
        registry.register_version(version, *files, {}, {})
    return registry


def test_a_promotion_and_a_rollback_are_logged(registry: ModelRegistry, events) -> None:
    registry.promote(V2, expected_active=V1)
    assert events() == [Event.MODEL_PROMOTED]
    assert registry.rollback(expected_active=V2) == V1
    assert events() == [Event.MODEL_PROMOTED, Event.MODEL_ROLLED_BACK]


def test_a_rollback_with_nothing_below_logs_no_rollback(registry: ModelRegistry, events) -> None:
    assert registry.rollback(expected_active=V1) is None
    assert events() == []


def test_a_refused_promotion_is_logged(registry: ModelRegistry, events) -> None:
    (registry.artifacts_dir / V2 / "ltr_model.joblib").write_bytes(b"SYNTHETIC TEST DATA: not the registered model")
    with pytest.raises(ValueError):
        registry.promote(V2, expected_active=V1)
    with pytest.raises(RegistryConflict):
        registry.promote(V2, expected_active="v_other")
    assert events() == [Event.MODEL_PROMOTION_FAILED] * 2


def test_a_refused_rollback_is_logged(registry: ModelRegistry, events) -> None:
    with pytest.raises(RegistryConflict):
        registry.rollback(expected_active="v_other")
    assert events() == [Event.MODEL_PROMOTION_FAILED]


def test_the_registry_command_writes_events_to_stderr_as_json(registry: ModelRegistry) -> None:
    command = [sys.executable, "-m", "app.registry_cli", "promote", V2, "--expected-active", V1]
    done = subprocess.run(
        [*command, "--registry-dir", str(registry.artifacts_dir)], cwd=BACKEND, capture_output=True, text=True
    )
    assert done.returncode == 0, done.stderr
    assert done.stdout == f"promoted {V2} (was {V1}); it takes effect when the app restarts\n"
    assert Event.MODEL_PROMOTED in [json.loads(line).get("event") for line in done.stderr.splitlines()]


# --- Startup ----------------------------------------------------------------


@pytest.fixture
def isolated(monkeypatch: pytest.MonkeyPatch, registry: ModelRegistry) -> Iterator[None]:
    """The app starts on the test's registry; the engine and explainer singletons are restored afterwards."""
    monkeypatch.setattr(CatalogQueryEngine, "_instance", None)
    monkeypatch.setattr(SHAPExplainer, "_instance", None)
    monkeypatch.setattr(SHAPExplainer, "_unavailable", None)
    monkeypatch.setattr(settings, "ARTIFACTS_DIR", registry.artifacts_dir)
    yield
    leftover = CatalogQueryEngine._instance
    if leftover is not None and leftover.conn is not None:
        leftover.close()


def _start() -> Dict[str, Any]:
    with TestClient(app) as client:
        return dict(client.get("/metrics").json()["subsystems"])


@pytest.mark.parametrize("damaged", ["active_version.txt", f"{V1}/ltr_model.joblib", f"{V1}/planets.parquet"])
def test_an_artifact_that_does_not_load_is_logged(registry: ModelRegistry, isolated: None, events, damaged) -> None:
    (registry.artifacts_dir / damaged).write_bytes(b"SYNTHETIC TEST DATA: damaged")
    if damaged.endswith(".parquet"):  # the app starts and answers 503 at /ready
        assert _start()["duckdb"] == {"status": "error"}
    else:
        with pytest.raises((ArtifactResolutionError, ArtifactIntegrityError)):  # the app refuses to start
            _start()
    assert Event.ARTIFACT_LOAD_FAILED in events()


def test_a_broken_history_is_logged_and_reported_as_0(registry: ModelRegistry, isolated: None, events) -> None:
    registry.promote(V2, expected_active=V1)
    history = registry.artifacts_dir / "promotion_history.jsonl"
    history.write_bytes(history.read_bytes().replace(b'"reason": ""', b'"reason": "edited"', 1))
    assert _start()["model_registry"]["model_promotion_history_valid"] == 0
    assert Event.PROMOTION_HISTORY_INVALID in events()


# --- Completeness -----------------------------------------------------------


def test_the_event_name_is_a_field_of_the_json_line() -> None:
    logger, lines = logging.getLogger("test.events"), []
    handler = logging.Handler()
    handler.setFormatter(JSONFormatter())
    handler.emit = lambda record: lines.append(json.loads(handler.format(record)))  # type: ignore[method-assign]
    logger.addHandler(handler)
    try:
        log_event(logger, logging.ERROR, Event.ARTIFACT_LOAD_FAILED, "reason %s", 1)
    finally:
        logger.removeHandler(handler)
    assert (lines[0]["event"], lines[0]["message"]) == ("artifact_load_failed", "reason 1")


def test_every_event_has_a_runbook_row_and_a_test() -> None:
    runbook, tests = RUNBOOK.read_text(encoding="utf-8"), Path(__file__).read_text(encoding="utf-8")
    for event in Event:
        assert f"| `{event.value}`" in runbook, f"{event.value} has no action in the runbook"
        assert f"Event.{event.name}" in tests, f"{event.value} is never made to happen"


def test_every_metric_of_these_subsystems_has_a_runbook_row() -> None:
    with TestClient(app) as client:
        client.get("/")
        subsystems = client.get("/metrics").json()["subsystems"]
    runbook = RUNBOOK.read_text(encoding="utf-8")
    for name, values in subsystems.items():
        for key in values:
            assert f"`{name}.{key}`" in runbook, f"{name}.{key} is not in the runbook"

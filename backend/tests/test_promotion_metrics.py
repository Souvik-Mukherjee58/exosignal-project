"""The registry's two metrics at /metrics (docs/design/d2-safe-promotion.md, Observability; decision D2-Q2).

model_promotion_history_valid: 1 if the history verified when the app started (a read-only check), else 0.
model_active_version_info: the version being served. A broken history does not stop the app: the served
version is still the checked pointer (ADR 0009/0010); the metric and an ERROR log line raise the alarm.
Every registry here is a copy of the committed version in tmp_path; nothing writes under backend/artifacts.
"""

import shutil
from pathlib import Path
from typing import Any, Dict, Iterator

import pytest
from fastapi.testclient import TestClient

from app.config import settings as app_settings
from app.main import app
from app.ml.explainability import SHAPExplainer
from app.ml.model_registry import ModelRegistry
from app.services.query_engine import CatalogQueryEngine

COMMITTED = Path(__file__).resolve().parents[1] / "artifacts"
COMMITTED_VERSION = (COMMITTED / "active_version.txt").read_text(encoding="utf-8").strip()
V1, V2 = "v_metrics_1", "v_metrics_2"


@pytest.fixture
def isolated(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """The engine and explainer singletons are restored afterwards, whatever a test did to them."""
    monkeypatch.setattr(CatalogQueryEngine, "_instance", None)
    monkeypatch.setattr(SHAPExplainer, "_instance", None)
    monkeypatch.setattr(SHAPExplainer, "_unavailable", None)
    yield
    leftover = CatalogQueryEngine._instance
    if leftover is not None and leftover.conn is not None:
        leftover.close()


@pytest.fixture
def promoted(tmp_path: Path) -> Path:
    """Two copies of the committed version registered; V1 was active and V2 promoted, so a history exists."""
    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    for version in (V1, V2):
        shutil.copytree(COMMITTED / COMMITTED_VERSION, artifacts / version)
        (artifacts / version / "registry_entry.json").unlink(missing_ok=True)
    (artifacts / "active_version.txt").write_text(V1)
    reg = ModelRegistry(artifacts_dir=str(artifacts))
    for version in (V1, V2):
        reg.register_version(
            version, str(artifacts / version / "ltr_model.joblib"), str(artifacts / version / "planets.parquet"), {}, {}
        )
    reg.promote(V2, expected_active=V1)
    return artifacts


def _registry_metrics(monkeypatch: pytest.MonkeyPatch, artifacts: Path) -> Dict[str, Any]:
    monkeypatch.setattr(app_settings, "ARTIFACTS_DIR", artifacts)
    with TestClient(app) as client:  # the context runs the app's startup
        response = client.get("/metrics")
    assert response.status_code == 200
    return response.json()["subsystems"]["model_registry"]


def test_a_valid_history_reports_1_and_the_served_version(monkeypatch, isolated, promoted) -> None:
    metrics = _registry_metrics(monkeypatch, promoted)
    assert metrics["model_promotion_history_valid"] == 1
    assert metrics["model_active_version_info"] == {"version": V2}


def test_a_broken_history_at_startup_reports_0_logs_an_error_and_still_serves(
    monkeypatch, isolated, promoted, caplog
) -> None:
    history = promoted / "promotion_history.jsonl"
    history.write_bytes(history.read_bytes().replace(b'"reason": ""', b'"reason": "edited"', 1))
    before = history.read_bytes()
    with caplog.at_level("ERROR"):
        metrics = _registry_metrics(monkeypatch, promoted)
    assert metrics["model_promotion_history_valid"] == 0
    assert metrics["model_active_version_info"] == {"version": V2}
    assert any(r.levelname == "ERROR" and "promotion history does not verify" in r.getMessage() for r in caplog.records)
    assert history.read_bytes() == before  # the check at startup is read-only


def test_a_registry_that_never_promoted_reports_1(monkeypatch, isolated, tmp_path) -> None:
    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    shutil.copytree(COMMITTED / COMMITTED_VERSION, artifacts / V1)
    (artifacts / "active_version.txt").write_text(V1)
    metrics = _registry_metrics(monkeypatch, artifacts)
    assert metrics["model_promotion_history_valid"] == 1
    assert metrics["model_active_version_info"] == {"version": V1}
    assert not (artifacts / "promotion_history.jsonl").exists()  # the app never writes the history

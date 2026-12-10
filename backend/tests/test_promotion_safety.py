"""Safe promotion (docs/design/d2-safe-promotion.md): checks before any write, the hash-chained history, rollback
as a stack, compare-and-swap, recovery of the history, and the registry CLI.

Every registry here lives in tmp_path; nothing writes under the committed backend/artifacts.
"""

import json
from pathlib import Path
from typing import List, Tuple

import pytest

from app.ml import promotion_checks
from app.ml.model_registry import ModelRegistry

G, A, B, C = "v_genesis", "v_a", "v_b", "v_c"
COMMITTED_ARTIFACTS = Path(__file__).resolve().parents[1] / "artifacts"


def _make_version(artifacts: Path, version: str) -> None:
    (artifacts / version).mkdir(parents=True)
    # SYNTHETIC TEST DATA: placeholder bytes whose SHA-256 is real; serving's checks only hash them.
    (artifacts / version / "ltr_model.joblib").write_bytes(f"SYNTHETIC TEST DATA model {version}".encode())
    (artifacts / version / "planets.parquet").write_bytes(f"SYNTHETIC TEST DATA parquet {version}".encode())


def _register(reg: ModelRegistry, artifacts: Path, version: str) -> None:
    reg.register_version(
        version, str(artifacts / version / "ltr_model.joblib"), str(artifacts / version / "planets.parquet"), {}, {}
    )


@pytest.fixture
def registry(tmp_path: Path) -> Tuple[ModelRegistry, Path]:
    """Versions G, A, B and C registered; G is active (an existing deployment with no history yet)."""
    artifacts = tmp_path / "artifacts"
    for version in (G, A, B, C):
        _make_version(artifacts, version)
    (artifacts / "active_version.txt").write_text(G)
    reg = ModelRegistry(artifacts_dir=str(artifacts))
    for version in (G, A, B, C):
        _register(reg, artifacts, version)
    return reg, artifacts


def _pointer(artifacts: Path) -> str:
    return (artifacts / "active_version.txt").read_text().strip()


def _history_lines(artifacts: Path) -> List[str]:
    path = artifacts / "promotion_history.jsonl"
    return path.read_text(encoding="utf-8").splitlines() if path.exists() else []


def _corrupt(artifacts: Path, version: str, name: str = "ltr_model.joblib") -> None:
    with open(artifacts / version / name, "ab") as handle:
        handle.write(b"\0")


# ── F1: registration ─────────────────────────────────────────────────────────────────────────────────


def test_register_refuses_a_missing_model_file(registry) -> None:
    reg, artifacts = registry
    (artifacts / "v_new").mkdir()
    (artifacts / "v_new" / "planets.parquet").write_bytes(b"SYNTHETIC TEST DATA")
    with pytest.raises(promotion_checks.RegistrationRefused, match="ltr_model.joblib"):
        _register(reg, artifacts, "v_new")
    assert not (artifacts / "v_new" / "registry_entry.json").exists()


def test_register_refuses_a_missing_parquet_file(registry) -> None:
    reg, artifacts = registry
    (artifacts / "v_new").mkdir()
    (artifacts / "v_new" / "ltr_model.joblib").write_bytes(b"SYNTHETIC TEST DATA")
    with pytest.raises(promotion_checks.RegistrationRefused, match="planets.parquet"):
        _register(reg, artifacts, "v_new")
    assert not (artifacts / "v_new" / "registry_entry.json").exists()


# ── F2: checks before any write ──────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("name", ["ltr_model.joblib", "planets.parquet"])
def test_promote_refuses_a_file_whose_hash_changed(registry, name) -> None:
    # The design doc's headline symptom: before D2 this promotion succeeded and serving refused it at startup.
    reg, artifacts = registry
    _corrupt(artifacts, B, name)
    with pytest.raises(promotion_checks.PromotionRefused, match="SHA-256"):
        reg.promote(B)
    assert _pointer(artifacts) == G
    assert _history_lines(artifacts) == []
    assert json.loads((artifacts / "registry.json").read_text()).get("pending") is None


@pytest.mark.parametrize("bad", [None, "XYZ", "A" * 64])
def test_promote_refuses_a_malformed_hash(registry, bad) -> None:
    reg, artifacts = registry
    entry_path = artifacts / B / "registry_entry.json"
    entry = json.loads(entry_path.read_text())
    entry["artifacts"]["model"]["sha256"] = bad
    entry_path.write_text(json.dumps(entry))
    with pytest.raises(promotion_checks.PromotionRefused):
        reg.promote(B)
    assert _pointer(artifacts) == G

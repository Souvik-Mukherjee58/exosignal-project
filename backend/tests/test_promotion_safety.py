"""Safe promotion (docs/design/d2-safe-promotion.md): checks before any write, the hash-chained history, rollback
as a stack, compare-and-swap, recovery of the history, and the registry CLI.

Every registry here lives in tmp_path; nothing writes under the committed backend/artifacts.
"""

import json
from pathlib import Path
from typing import List, Tuple

import pytest

from app.ml import promotion_checks, promotion_history
from app.ml.model_registry import ModelRegistry, RegistryConflict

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


def test_rollback_refuses_a_target_that_fails_its_hashes(registry) -> None:
    reg, artifacts = registry
    reg.promote(A)
    reg.promote(B)
    _corrupt(artifacts, A)
    with pytest.raises(promotion_checks.PromotionRefused, match="SHA-256"):
        reg.rollback()
    assert _pointer(artifacts) == B
    assert [json.loads(line)["action"] for line in _history_lines(artifacts)] == ["genesis", "promote", "promote"]


def test_promoting_the_active_version_again_writes_no_record(registry) -> None:
    reg, artifacts = registry
    reg.promote(A)
    reg.promote(A)
    assert [json.loads(line)["action"] for line in _history_lines(artifacts)] == ["genesis", "promote"]


# ── F3: the hash-chained history ─────────────────────────────────────────────────────────────────────


def test_the_first_promote_writes_genesis_then_its_record_chained(registry) -> None:
    reg, artifacts = registry
    reg.promote(A, reason="first", actor="tester")
    first, second = [json.loads(line) for line in _history_lines(artifacts)]
    assert (first["seq"], first["action"], first["version"], first["previous"]) == (1, "genesis", G, None)
    assert (second["seq"], second["action"], second["version"], second["previous"]) == (2, "promote", A, G)
    assert (second["actor"], second["reason"]) == ("tester", "first")
    assert first["prev_hash"] == "0" * 64
    assert second["prev_hash"] == first["hash"]
    entry = json.loads((artifacts / A / "registry_entry.json").read_text())
    assert second["model_sha256"] == entry["artifacts"]["model"]["sha256"]
    assert second["parquet_sha256"] == entry["artifacts"]["parquet"]["sha256"]


def test_reads_never_write_the_history(registry) -> None:
    reg, artifacts = registry
    reg.list_versions()
    reg.get_active_version()
    reg.verify_history()
    assert not (artifacts / "promotion_history.jsonl").exists()


def test_history_init_writes_the_genesis_record_once(registry) -> None:
    reg, artifacts = registry
    reg.init_history()
    reg.init_history()
    assert [json.loads(line)["action"] for line in _history_lines(artifacts)] == ["genesis"]


def test_verify_passes_after_promotions_and_rollbacks(registry) -> None:
    reg, _ = registry
    reg.promote(A)
    reg.promote(B)
    reg.rollback()
    report = reg.verify_history()
    assert report.ok, report.problem


def test_verify_reports_the_first_broken_line(registry) -> None:
    reg, artifacts = registry
    reg.promote(A)
    reg.promote(B)
    path = artifacts / "promotion_history.jsonl"
    lines = path.read_text(encoding="utf-8").splitlines()
    record = json.loads(lines[1])
    record["reason"] = "edited by hand"
    lines[1] = json.dumps(record, sort_keys=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    report = reg.verify_history()
    assert not report.ok
    assert report.first_bad_seq == 2


def test_verify_flags_reordered_lines(registry) -> None:
    reg, artifacts = registry
    reg.promote(A)
    reg.promote(B)
    path = artifacts / "promotion_history.jsonl"
    lines = path.read_text(encoding="utf-8").splitlines()
    path.write_text("\n".join([lines[0], lines[2], lines[1]]) + "\n", encoding="utf-8")
    assert not reg.verify_history().ok


def test_verify_flags_a_history_out_of_sync_with_the_pointer(registry) -> None:
    reg, artifacts = registry
    reg.promote(A)
    (artifacts / "active_version.txt").write_text(C)  # changed outside the registry
    report = reg.verify_history()
    assert not report.ok
    assert "pointer" in report.problem


def test_verify_flags_a_deleted_history(registry) -> None:
    reg, artifacts = registry
    reg.promote(A)
    (artifacts / "promotion_history.jsonl").unlink()
    report = reg.verify_history()
    assert not report.ok
    assert "missing" in report.problem


def test_verify_accepts_a_deployment_that_never_promoted(registry) -> None:
    reg, _ = registry
    assert reg.verify_history().ok


def test_verify_flags_a_changed_file_of_the_active_version(registry) -> None:
    reg, artifacts = registry
    reg.promote(A)
    _corrupt(artifacts, A, "planets.parquet")
    report = reg.verify_history()
    assert not report.ok
    assert "SHA-256" in report.problem


def test_mutations_refuse_while_the_chain_is_broken(registry) -> None:
    # Decision D2-Q2 (pending): refusing is the safer default until it is decided.
    reg, artifacts = registry
    reg.promote(A)
    path = artifacts / "promotion_history.jsonl"
    path.write_text(path.read_text(encoding="utf-8").replace('"promote"', '"rollback"'), encoding="utf-8")
    with pytest.raises(promotion_history.HistoryBroken):
        reg.promote(B)
    assert _pointer(artifacts) == A


# ── F7: recovery of the history ──────────────────────────────────────────────────────────────────────


def test_a_torn_last_line_is_repaired_by_recovery(registry) -> None:
    reg, artifacts = registry
    reg.promote(A)
    path = artifacts / "promotion_history.jsonl"
    with open(path, "ab") as handle:
        handle.write(b'{"seq": 3, "action": "prom')  # a crash in the middle of an append
    reg.recover()
    assert path.read_bytes().endswith(b"\n")
    assert len(_history_lines(artifacts)) == 2
    assert reg.verify_history().ok


def test_a_complete_but_tampered_line_is_never_truncated(registry) -> None:
    reg, artifacts = registry
    reg.promote(A)
    path = artifacts / "promotion_history.jsonl"
    path.write_text(path.read_text(encoding="utf-8").replace(f'"{A}"', '"v_x"', 1), encoding="utf-8")
    before = path.read_bytes()
    reg.recover()
    assert path.read_bytes() == before


def test_a_failed_append_is_completed_by_recovery(registry, monkeypatch) -> None:
    reg, artifacts = registry
    real_append = ModelRegistry._append_history_locked
    failed = {"done": False}

    def append_fails_once(self, record):
        if record["action"] == "promote" and not failed["done"]:
            failed["done"] = True
            raise OSError("No space left on device")
        real_append(self, record)

    monkeypatch.setattr(ModelRegistry, "_append_history_locked", append_fails_once)
    reg.promote(A)  # live: the pointer switched before the append
    assert _pointer(artifacts) == A
    assert [json.loads(line)["action"] for line in _history_lines(artifacts)] == ["genesis"]
    reg.recover()
    assert [json.loads(line)["action"] for line in _history_lines(artifacts)] == ["genesis", "promote"]
    reg.recover()
    assert len(_history_lines(artifacts)) == 2
    assert reg.verify_history().ok


# ── F4: rollback as a stack ──────────────────────────────────────────────────────────────────────────


def test_rollback_walks_back_through_the_history(registry) -> None:
    # The design doc's example with an existing pointer G: [G,A], [G,A,B], [G,A], [G,A,C], [G,A], [G].
    reg, artifacts = registry
    reg.promote(A)
    reg.promote(B)
    assert reg.rollback() == A
    reg.promote(C)
    assert reg.rollback() == A
    assert reg.rollback() == G
    assert reg.rollback() is None  # one entry left: refused
    assert _pointer(artifacts) == G
    actions = [json.loads(line)["action"] for line in _history_lines(artifacts)]
    assert actions == ["genesis", "promote", "promote", "rollback", "promote", "rollback", "rollback"]


def test_rollback_with_one_entry_is_refused_and_writes_nothing(registry) -> None:
    reg, artifacts = registry
    assert reg.rollback() is None
    assert _pointer(artifacts) == G
    assert _history_lines(artifacts) == []


def test_rollback_refuses_when_the_history_is_out_of_sync_with_the_pointer(registry) -> None:
    reg, artifacts = registry
    reg.promote(A)
    reg.promote(B)
    (artifacts / "active_version.txt").write_text(C)  # changed outside the registry
    lines = _history_lines(artifacts)
    with pytest.raises(promotion_history.HistoryBroken, match="pointer"):
        reg.rollback()
    assert _pointer(artifacts) == C
    assert _history_lines(artifacts) == lines


def test_an_empty_history_file_left_by_a_crash_still_gets_its_genesis(registry) -> None:
    # A crash inside the first append, after os.open created the file and before its write, leaves it empty.
    reg, artifacts = registry
    (artifacts / "promotion_history.jsonl").write_bytes(b"")
    reg.promote(A)
    assert [json.loads(line)["action"] for line in _history_lines(artifacts)] == ["genesis", "promote"]
    assert reg.rollback() == G


# ── F5: compare-and-swap ─────────────────────────────────────────────────────────────────────────────


def test_a_stale_expected_active_is_a_conflict_naming_the_actual_version(registry) -> None:
    reg, artifacts = registry
    reg.promote(A, expected_active=G)
    lines = _history_lines(artifacts)
    with pytest.raises(RegistryConflict, match=f"expected {G}, but the active version is {A}"):
        reg.promote(B, expected_active=G)
    assert _pointer(artifacts) == A
    assert _history_lines(artifacts) == lines


def test_rollback_with_a_stale_expected_active_is_a_conflict(registry) -> None:
    reg, artifacts = registry
    reg.promote(A)
    reg.promote(B)
    lines = _history_lines(artifacts)
    with pytest.raises(RegistryConflict, match=f"expected {A}, but the active version is {B}"):
        reg.rollback(expected_active=A)
    assert _pointer(artifacts) == B
    assert _history_lines(artifacts) == lines


def test_a_conflict_is_checked_before_the_promotion_checks(registry) -> None:
    # A stale operator view is reported as the conflict it is, even when the target would also be refused.
    reg, artifacts = registry
    reg.promote(A)
    _corrupt(artifacts, B)
    with pytest.raises(RegistryConflict):
        reg.promote(B, expected_active=G)

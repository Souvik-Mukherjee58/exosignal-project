"""Rollback past a broken promotion history (decision D2-Q2; docs/design/d2-safe-promotion.md).

A broken chain makes promote and plain rollback refuse (exit 4). The incident path rolls back to an explicit,
checked version, moves the broken file aside byte-identical, and starts a new chain whose genesis carries the
reason and the broken file's SHA-256. Crash tests kill a real process before each of its writes; after
recovery (run twice) the registry is in one of the two valid states.
"""

import hashlib
import json
import subprocess
import sys
from pathlib import Path
from typing import List, Tuple

import pytest

from app.ml.model_registry import ModelRegistry
from app.registry_cli import main

CHILD = Path(__file__).with_name("promotion_child.py")
G, A, B = "v_genesis", "v_a", "v_b"
HISTORY = "promotion_history.jsonl"


@pytest.fixture
def broken(tmp_path: Path) -> Tuple[ModelRegistry, Path, bytes]:
    """G -> A -> B promoted, then one complete history line edited: the chain is broken, B is active."""
    artifacts = tmp_path / "artifacts"
    for version in (G, A, B):
        (artifacts / version).mkdir(parents=True)
        # SYNTHETIC TEST DATA: placeholder bytes whose SHA-256 is real.
        (artifacts / version / "ltr_model.joblib").write_bytes(f"SYNTHETIC TEST DATA model {version}".encode())
        (artifacts / version / "planets.parquet").write_bytes(f"SYNTHETIC TEST DATA parquet {version}".encode())
    (artifacts / "active_version.txt").write_text(G)
    reg = ModelRegistry(artifacts_dir=str(artifacts))
    for version in (G, A, B):
        reg.register_version(
            version, str(artifacts / version / "ltr_model.joblib"), str(artifacts / version / "planets.parquet"), {}, {}
        )
    reg.promote(A)
    reg.promote(B)
    lines = (artifacts / HISTORY).read_bytes().splitlines(keepends=True)
    lines[1] = lines[1].replace(b'"reason": ""', b'"reason": "edited"')
    (artifacts / HISTORY).write_bytes(b"".join(lines))
    assert not reg.verify_history().ok
    return reg, artifacts, (artifacts / HISTORY).read_bytes()


def _pointer(artifacts: Path) -> str:
    return (artifacts / "active_version.txt").read_text().strip()


def _asides(artifacts: Path) -> List[Path]:
    return sorted(artifacts.glob("promotion_history.broken-*.jsonl"))


def _incident(artifacts: Path, *extra: str) -> int:
    return main(["rollback", "--registry-dir", str(artifacts), "--to", A, "--expected-active", B, *extra])


def test_plain_rollback_and_promote_refuse_a_broken_chain(broken) -> None:
    _, artifacts, before = broken
    assert main(["rollback", "--expected-active", B, "--registry-dir", str(artifacts)]) == 4
    assert main(["promote", G, "--expected-active", B, "--registry-dir", str(artifacts)]) == 4
    assert _pointer(artifacts) == B
    assert (artifacts / HISTORY).read_bytes() == before


def test_an_incident_rollback_starts_a_valid_new_chain_and_keeps_the_broken_file(broken) -> None:
    reg, artifacts, before = broken
    assert _incident(artifacts, "--broken-history-ack", "INC-1 bad model", "--actor", "oncall") == 0
    assert _pointer(artifacts) == A
    assert reg.verify_history().ok
    (genesis,) = reg.history_records()
    assert (genesis["action"], genesis["version"], genesis["reason"], genesis["actor"]) == (
        "genesis",
        A,
        "INC-1 bad model",
        "oncall",
    )
    (aside,) = _asides(artifacts)
    assert aside.read_bytes() == before
    assert genesis["broken_history_sha256"] == hashlib.sha256(before).hexdigest()
    assert genesis["broken_history_file"] == aside.name
    assert json.loads((artifacts / "registry.json").read_text()).get("pending") is None
    assert main(["rollback", "--expected-active", A, "--registry-dir", str(artifacts)]) == 1  # a one-entry stack


def test_the_incident_rollback_is_logged_at_error(broken, caplog) -> None:
    _, artifacts, _ = broken
    with caplog.at_level("ERROR", logger="app.ml.model_registry"):
        assert _incident(artifacts, "--broken-history-ack", "INC-2") == 0
    assert any(r.levelname == "ERROR" and "Incident rollback" in r.getMessage() for r in caplog.records)


def test_the_target_must_be_named_with_the_ack(broken) -> None:
    _, artifacts, before = broken
    assert main(["rollback", "--expected-active", B, "--to", A, "--registry-dir", str(artifacts)]) == 2
    assert (
        main(["rollback", "--expected-active", B, "--broken-history-ack", "x", "--registry-dir", str(artifacts)]) == 2
    )
    assert (artifacts / HISTORY).read_bytes() == before


@pytest.mark.parametrize("reason", ["", "   "])
def test_the_ack_needs_a_reason(broken, reason) -> None:
    _, artifacts, before = broken
    assert _incident(artifacts, "--broken-history-ack", reason) == 1
    assert (_pointer(artifacts), (artifacts / HISTORY).read_bytes(), _asides(artifacts)) == (B, before, [])


def test_the_ack_on_a_history_that_verifies_is_refused(broken) -> None:
    _, artifacts, _ = broken
    assert _incident(artifacts, "--broken-history-ack", "INC-3") == 0
    lines = (artifacts / HISTORY).read_bytes()
    assert (
        main(
            [
                "rollback",
                "--registry-dir",
                str(artifacts),
                "--to",
                G,
                "--expected-active",
                A,
                "--broken-history-ack",
                "again",
            ]
        )
        == 1
    )
    assert (_pointer(artifacts), (artifacts / HISTORY).read_bytes()) == (A, lines)


def test_the_target_must_pass_its_checks(broken) -> None:
    _, artifacts, before = broken
    with open(artifacts / A / "ltr_model.joblib", "ab") as handle:
        handle.write(b"\0")
    assert _incident(artifacts, "--broken-history-ack", "INC-4") == 1
    assert (_pointer(artifacts), (artifacts / HISTORY).read_bytes(), _asides(artifacts)) == (B, before, [])


def test_a_stale_expected_active_is_a_conflict(broken) -> None:
    _, artifacts, before = broken
    argv = ["rollback", "--registry-dir", str(artifacts), "--to", A, "--expected-active", G]
    assert main([*argv, "--broken-history-ack", "INC-5"]) == 3
    assert (_pointer(artifacts), (artifacts / HISTORY).read_bytes(), _asides(artifacts)) == (B, before, [])


# ── crashes: a real process is killed before each write; recovery (twice) leaves a valid state ─────────────


def _run_child(artifacts: Path, *args: str) -> int:
    done = subprocess.run(
        [sys.executable, str(CHILD), str(artifacts), *args], capture_output=True, text=True, timeout=120
    )
    return done.returncode


def _assert_recovered(reg: ModelRegistry, artifacts: Path, before: bytes, expect_pointer: str) -> None:
    reg.recover()
    reg.recover()  # idempotent
    assert json.loads((artifacts / "registry.json").read_text()).get("pending") is None
    assert _pointer(artifacts) == expect_pointer
    if expect_pointer == B:  # aborted: nothing changed
        assert (artifacts / HISTORY).read_bytes() == before
        assert _asides(artifacts) == []
    else:  # completed: the broken file kept byte-identical, a valid new chain
        (aside,) = _asides(artifacts)
        assert aside.read_bytes() == before
        assert reg.verify_history().ok
        assert [(r["action"], r["version"]) for r in reg.history_records()] == [("genesis", A)]


@pytest.mark.parametrize(
    ("point", "expect_pointer"),
    [("before_pointer", B), ("before_move", A), ("before_genesis", A), ("before_finalize", A)],
)
def test_a_crash_inside_the_incident_rollback_is_recovered(broken, point, expect_pointer) -> None:
    reg, artifacts, before = broken
    assert _run_child(artifacts, "incident_crash", point, A, B, "INC-crash") == 7
    _assert_recovered(reg, artifacts, before, expect_pointer)


def test_a_crash_inside_the_recovery_of_an_incident_is_recovered(broken) -> None:
    reg, artifacts, before = broken
    assert _run_child(artifacts, "incident_crash", "before_genesis", A, B, "INC-crash") == 7
    assert _run_child(artifacts, "incident_recovery_crash_before_genesis") == 7
    _assert_recovered(reg, artifacts, before, A)

"""Crash consistency of promotion (docs/design/d2-safe-promotion.md, "Write order and crash points").

A child process (tests/promotion_child.py, tests/registry_child.py) is killed with os._exit between two writes, or
inside one. After each kill and a recovery the pointer names a version that passes its hashes, the history verifies,
and it holds exactly the records the design doc's table says. A kill inside recovery, then recovery again, also
gives a valid state.
"""

import json
import subprocess
import sys
from pathlib import Path
from typing import List

import pytest

from app.artifacts import resolve_active_artifact, verify_required_pickles
from app.ml.model_registry import ModelRegistry

CHILD = Path(__file__).with_name("promotion_child.py")
ADR8_CHILD = Path(__file__).with_name("registry_child.py")
OLD, NEW, OTHER = "v_old", "v_new", "v_other"
CRASH = 7
CAS_REPEATS = 20


def _make_version(artifacts: Path, version: str) -> None:
    (artifacts / version).mkdir(parents=True)
    (artifacts / version / "ltr_model.joblib").write_bytes(f"SYNTHETIC TEST DATA model {version}".encode())
    (artifacts / version / "planets.parquet").write_bytes(f"SYNTHETIC TEST DATA parquet {version}".encode())


@pytest.fixture
def registry(tmp_path: Path):
    artifacts = tmp_path / "artifacts"
    for version in (OLD, NEW, OTHER):
        _make_version(artifacts, version)
    (artifacts / "active_version.txt").write_text(OLD)
    reg = ModelRegistry(artifacts_dir=str(artifacts))
    for version in (OLD, NEW, OTHER):
        reg.register_version(
            version, str(artifacts / version / "ltr_model.joblib"), str(artifacts / version / "planets.parquet"), {}, {}
        )
    return reg, artifacts


def _run(child: Path, artifacts: Path, scenario: str, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(child), str(artifacts), scenario, *args], capture_output=True, text=True, timeout=120
    )


def _crashed(result: subprocess.CompletedProcess) -> None:
    assert result.returncode == CRASH, f"the child did not crash where planned: {result.returncode}\n{result.stderr}"


def _actions(artifacts: Path) -> List[str]:
    path = artifacts / "promotion_history.jsonl"
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    return [json.loads(line)["action"] for line in lines]


def _assert_valid(reg: ModelRegistry, artifacts: Path, active: str, actions: List[str]) -> None:
    assert (artifacts / "active_version.txt").read_text().strip() == active
    verify_required_pickles(resolve_active_artifact(artifacts))  # the served version passes its hashes
    report = reg.verify_history()
    assert report.ok, report.problem
    assert _actions(artifacts) == actions
    assert json.loads((artifacts / "registry.json").read_text()).get("pending") is None
    assert sorted(artifacts.rglob("*.tmp")) == []


def test_crash_after_genesis_leaves_a_valid_history(registry) -> None:  # P1
    reg, artifacts = registry
    _crashed(_run(CHILD, artifacts, "crash_after_genesis", NEW))
    reg.recover()
    _assert_valid(reg, artifacts, OLD, ["genesis"])


def test_crash_after_intent_is_aborted(registry) -> None:  # P2
    reg, artifacts = registry
    _crashed(_run(ADR8_CHILD, artifacts, "crash_after_intent", NEW))
    reg.recover()
    _assert_valid(reg, artifacts, OLD, ["genesis"])


def test_crash_inside_pointer_write_is_aborted(registry) -> None:  # P3'
    reg, artifacts = registry
    _crashed(_run(ADR8_CHILD, artifacts, "crash_during_pointer_replace", NEW))
    reg.recover()
    _assert_valid(reg, artifacts, OLD, ["genesis"])


def test_crash_after_commit_appends_the_record_once(registry) -> None:  # P3
    reg, artifacts = registry
    _crashed(_run(CHILD, artifacts, "crash_after_commit", NEW))
    assert _actions(artifacts) == ["genesis"]
    reg.recover()
    reg.recover()
    _assert_valid(reg, artifacts, NEW, ["genesis", "promote"])


def test_a_torn_append_is_repaired_and_rolled_forward(registry) -> None:  # P4'
    reg, artifacts = registry
    _crashed(_run(CHILD, artifacts, "crash_inside_append", NEW))
    assert not (artifacts / "promotion_history.jsonl").read_bytes().endswith(b"\n")
    reg.recover()
    _assert_valid(reg, artifacts, NEW, ["genesis", "promote"])


def test_crash_after_append_finalises_without_a_second_record(registry) -> None:  # P4
    reg, artifacts = registry
    _crashed(_run(CHILD, artifacts, "crash_after_append", NEW))
    assert _actions(artifacts) == ["genesis", "promote"]
    reg.recover()
    _assert_valid(reg, artifacts, NEW, ["genesis", "promote"])


@pytest.mark.parametrize(
    "first_crash, recovery_crash",
    [
        ("crash_inside_append", "crash_in_recovery_after_repair"),
        ("crash_after_commit", "crash_in_recovery_after_append"),
        ("crash_after_commit", "crash_in_recovery_after_finalize"),
    ],
)
def test_recovery_survives_a_crash_inside_itself(registry, first_crash, recovery_crash) -> None:
    reg, artifacts = registry
    _crashed(_run(CHILD, artifacts, first_crash, NEW))
    _crashed(_run(CHILD, artifacts, recovery_crash))
    reg.recover()
    _assert_valid(reg, artifacts, NEW, ["genesis", "promote"])

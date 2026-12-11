"""Compare-and-swap between processes (docs/design/d2-safe-promotion.md, "Compare-and-swap", F5).

Two real processes start from the same view of the active version and wait on a start file, so their calls
race. The ADR 0008 lock serialises them; CAS makes the second one fail with RegistryConflict (exit 3 in the
child) naming the version the first one made active. Each scenario repeats 20 times in a fresh registry.
"""

import subprocess
import sys
import time
from pathlib import Path
from typing import List, Tuple

import pytest

from app.ml.model_registry import ModelRegistry

CHILD = Path(__file__).with_name("promotion_child.py")
G, A, B = "v_genesis", "v_a", "v_b"
REPEATS = 20
CONFLICT = 3


def _fresh_registry(root: Path) -> Tuple[ModelRegistry, Path]:
    artifacts = root / "artifacts"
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
    return reg, artifacts


def _race(artifacts: Path, calls: List[List[str]]) -> List[Tuple[int, str]]:
    """Start one child per call, release them together, and return (exit code, stdout) per child."""
    go = artifacts.parent / "go"
    children = [
        subprocess.Popen(
            [sys.executable, str(CHILD), str(artifacts), "cas", str(go), *call],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for call in calls
    ]
    for child in children:  # each child prints "ready" once imported, then waits for the start file
        assert child.stdout is not None and child.stdout.readline().strip() == "ready"
    go.write_text("go")
    results = []
    for child in children:
        out, err = child.communicate(timeout=120)
        assert child.returncode in (0, CONFLICT), err
        results.append((child.returncode, out.strip()))
    return results


@pytest.mark.parametrize("repeat", range(REPEATS))
def test_two_processes_one_winner(tmp_path: Path, repeat: int) -> None:
    reg, artifacts = _fresh_registry(tmp_path)
    results = _race(artifacts, [["promote", A, G], ["promote", B, G]])
    codes = sorted(code for code, _ in results)
    assert codes == [0, CONFLICT]
    winner = (artifacts / "active_version.txt").read_text().strip()
    loser_message = next(out for code, out in results if code == CONFLICT)
    assert f"expected {G}, but the active version is {winner}" in loser_message
    assert winner in (A, B)
    assert reg.verify_history().ok
    assert [r["version"] for r in reg.history_records()] == [G, winner]


@pytest.mark.parametrize("repeat", range(REPEATS))
def test_promote_and_rollback_interleaved_keep_the_chain_valid(tmp_path: Path, repeat: int) -> None:
    reg, artifacts = _fresh_registry(tmp_path)
    reg.promote(A, expected_active=G)
    results = _race(artifacts, [["rollback", "-", A], ["promote", B, A]])
    assert sorted(code for code, _ in results) == [0, CONFLICT]
    active = (artifacts / "active_version.txt").read_text().strip()
    assert active in (G, B)  # the rollback won (back to G) or the promotion won (B)
    report = reg.verify_history()
    assert report.ok, report.problem
    assert reg.history_records()[-1]["action"] == ("rollback" if active == G else "promote")


def test_the_start_file_releases_children_that_are_already_waiting(tmp_path: Path) -> None:
    # A guard on the harness itself: the children must not start before the start file exists.
    _, artifacts = _fresh_registry(tmp_path)
    child = subprocess.Popen(
        [sys.executable, str(CHILD), str(artifacts), "cas", str(tmp_path / "go"), "promote", A, G],
        stdout=subprocess.PIPE,
        text=True,
    )
    assert child.stdout is not None and child.stdout.readline().strip() == "ready"
    time.sleep(0.3)
    assert (artifacts / "active_version.txt").read_text().strip() == G
    (tmp_path / "go").write_text("go")
    child.communicate(timeout=120)
    assert child.returncode == 0
    assert (artifacts / "active_version.txt").read_text().strip() == A

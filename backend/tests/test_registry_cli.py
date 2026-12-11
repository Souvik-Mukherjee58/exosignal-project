"""The registry CLI (docs/design/d2-safe-promotion.md, F6): commands, exit codes 0-4, and the registry-directory rule.

Every registry here lives in tmp_path; nothing writes under the committed backend/artifacts.
"""

import json
import subprocess
import sys
from pathlib import Path
from typing import List, Tuple

import pandas as pd
import pytest

from app.ml.model_registry import ModelRegistry
from app.registry_cli import COMMITTED_ARTIFACTS, main

BACKEND = Path(__file__).resolve().parents[1]
G, A, B = "v_genesis", "v_a", "v_b"
PLANETS = [f"SYNTHETIC-{i:02d}" for i in range(60)]


def _make_version(artifacts: Path, version: str, ranks: List[int]) -> None:
    (artifacts / version).mkdir(parents=True)
    # SYNTHETIC TEST DATA: placeholder model bytes and a two-column catalog with invented planet names and ranks.
    (artifacts / version / "ltr_model.joblib").write_bytes(f"SYNTHETIC TEST DATA model {version}".encode())
    pd.DataFrame({"planet_name": PLANETS, "priority_rank": ranks}).to_parquet(artifacts / version / "planets.parquet")


@pytest.fixture
def registry(tmp_path: Path) -> Tuple[ModelRegistry, Path]:
    """G active with no history; A ranks like G; B ranks in reverse."""
    artifacts = tmp_path / "artifacts"
    forward = list(range(1, len(PLANETS) + 1))
    for version, ranks in ((G, forward), (A, forward), (B, forward[::-1])):
        _make_version(artifacts, version, ranks)
    (artifacts / "active_version.txt").write_text(G)
    reg = ModelRegistry(artifacts_dir=str(artifacts))
    for version in (G, A, B):
        reg.register_version(
            version, str(artifacts / version / "ltr_model.joblib"), str(artifacts / version / "planets.parquet"), {}, {}
        )
    return reg, artifacts


def _pointer(artifacts: Path) -> str:
    return (artifacts / "active_version.txt").read_text().strip()


def _corrupt(artifacts: Path, version: str) -> None:
    with open(artifacts / version / "ltr_model.joblib", "ab") as handle:
        handle.write(b"\0")


def test_cli_refuses_the_committed_artifacts_directory(capsys) -> None:
    assert main(["history", "--registry-dir", str(COMMITTED_ARTIFACTS)]) == 2
    assert "committed artifacts" in capsys.readouterr().err


def test_the_committed_directory_is_backend_artifacts() -> None:
    assert COMMITTED_ARTIFACTS == BACKEND / "artifacts"


def test_cli_requires_a_registry_directory() -> None:
    assert main(["history"]) == 2


def test_cli_refuses_a_registry_directory_that_does_not_exist(tmp_path: Path) -> None:
    assert main(["verify", "--registry-dir", str(tmp_path / "missing")]) == 2


def test_cli_help_exits_0() -> None:
    assert main(["--help"]) == 0


def test_promote_and_rollback_require_the_expected_active_version(registry) -> None:
    _, artifacts = registry
    assert main(["promote", A, "--registry-dir", str(artifacts)]) == 2
    assert main(["rollback", "--registry-dir", str(artifacts)]) == 2
    assert _pointer(artifacts) == G


def test_cli_exit_codes(registry, capsys) -> None:
    _, artifacts = registry
    d = str(artifacts)
    assert main(["promote", A, "--expected-active", G, "--registry-dir", d]) == 0
    assert main(["promote", B, "--expected-active", G, "--registry-dir", d]) == 3
    assert f"expected {G}, but the active version is {A}" in capsys.readouterr().err
    _corrupt(artifacts, B)
    assert main(["promote", B, "--expected-active", A, "--registry-dir", d]) == 1
    assert main(["verify", "--registry-dir", d]) == 0  # B is corrupted but not active; the active A is intact
    _corrupt(artifacts, A)
    assert main(["verify", "--registry-dir", d]) == 4
    (artifacts / A / "ltr_model.joblib").write_bytes(f"SYNTHETIC TEST DATA model {A}".encode())
    assert main(["rollback", "--expected-active", A, "--registry-dir", d]) == 0
    assert main(["rollback", "--expected-active", G, "--registry-dir", d]) == 1  # one entry left
    assert main(["verify", "--registry-dir", d]) == 0
    assert _pointer(artifacts) == G


def test_promote_and_rollback_on_a_broken_chain_exit_4(registry) -> None:
    reg, artifacts = registry
    reg.promote(A)
    path = artifacts / "promotion_history.jsonl"
    path.write_text(path.read_text().replace(A, B), encoding="utf-8")  # an edited record
    d = str(artifacts)
    assert main(["promote", B, "--expected-active", A, "--registry-dir", d]) == 4
    assert main(["rollback", "--expected-active", A, "--registry-dir", d]) == 4
    assert _pointer(artifacts) == A


def test_history_prints_the_chain_and_legacy_prints_the_old_list(registry, capsys) -> None:
    reg, artifacts = registry
    reg.promote(A, reason="first")
    capsys.readouterr()
    assert main(["history", "--registry-dir", str(artifacts)]) == 0
    records = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [(r["seq"], r["action"], r["version"]) for r in records] == [(1, "genesis", G), (2, "promote", A)]
    assert main(["history", "--legacy", "--registry-dir", str(artifacts)]) == 0
    legacy = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [(r["from_version"], r["to_version"], r["reason"]) for r in legacy] == [(G, A, "first")]


def test_init_writes_genesis_once(registry, capsys) -> None:
    reg, artifacts = registry
    assert main(["init", "--actor", "ops", "--registry-dir", str(artifacts)]) == 0
    assert main(["init", "--registry-dir", str(artifacts)]) == 0
    assert [(r["action"], r["version"], r["actor"]) for r in reg.history_records()] == [("genesis", G, "ops")]
    assert main(["verify", "--registry-dir", str(artifacts)]) == 0


def test_compare_reports_spearman_overlap_and_rank_moves(registry, capsys) -> None:
    _, artifacts = registry
    capsys.readouterr()
    assert main(["compare", G, A, "--registry-dir", str(artifacts)]) == 0
    same = json.loads(capsys.readouterr().out)
    assert same["spearman"] == pytest.approx(1.0, abs=1e-12)
    assert same["top_k_overlap"] == {"top_10": 1.0, "top_25": 1.0, "top_50": 1.0}
    assert same["common_planets"] == 60
    assert all(move["move"] == 0 for move in same["largest_rank_moves"])
    assert main(["compare", G, B, "--registry-dir", str(artifacts)]) == 0
    reversed_ = json.loads(capsys.readouterr().out)
    assert reversed_["spearman"] == pytest.approx(-1.0, abs=1e-12)
    assert reversed_["top_k_overlap"] == {"top_10": 0.0, "top_25": 0.0, "top_50": pytest.approx(40 / 50, abs=1e-12)}
    first = reversed_["largest_rank_moves"][0]
    assert (first["planet"], first["rank_a"], first["rank_b"], first["move"]) == ("SYNTHETIC-00", 1, 60, 59)
    assert len(reversed_["largest_rank_moves"]) == 10


def test_promote_with_a_compare_threshold_refuses_a_ranking_that_moved_too_far(registry) -> None:
    reg, artifacts = registry
    d = str(artifacts)
    argv = ["--expected-active", G, "--require-compare-threshold", "0.9", "--registry-dir", d]
    assert main(["promote", B, *argv]) == 1
    assert _pointer(artifacts) == G
    assert reg.history_records() == []
    assert main(["promote", A, *argv]) == 0
    assert _pointer(artifacts) == A


def test_compare_refuses_an_unknown_version(registry) -> None:
    _, artifacts = registry
    assert main(["compare", G, "v_missing", "--registry-dir", str(artifacts)]) == 1


def test_the_module_runs_as_a_program(registry) -> None:
    _, artifacts = registry
    done = subprocess.run(
        [sys.executable, "-m", "app.registry_cli", "verify", "--registry-dir", str(artifacts)],
        cwd=BACKEND,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert (done.returncode, done.stdout.strip()) == (0, "ok")

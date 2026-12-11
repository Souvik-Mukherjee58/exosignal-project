"""Characterization tests of the pipeline CLI (python -m app.pipeline): what each command prints today.

SYNTHETIC TEST DATA: every artifact directory, manifest, importance file, registry entry and benchmark report here
is made up in tmp_path; nothing reads the committed artifacts.
"""

import json
import sys
from pathlib import Path
from typing import Any, Dict, List

import pytest

from app import pipeline
from app.ml.evaluation import RankingBenchmarkSuite
from app.ml.model_registry import ModelRegistry


def _run(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], *argv: str) -> str:
    monkeypatch.setattr(sys, "argv", ["app.pipeline", *argv])
    pipeline.main()
    return capsys.readouterr().out


# ── inspect ──────────────────────────────────────────────────────────────────────────────────────────


def test_inspect_without_an_active_version(tmp_path: Path, monkeypatch, capsys) -> None:
    out = _run(monkeypatch, capsys, "inspect", "--artifacts-dir", str(tmp_path))
    assert out == "No active artifact version found.\n"


def test_inspect_reports_a_missing_manifest(tmp_path: Path, monkeypatch, capsys) -> None:
    (tmp_path / "active_version.txt").write_text("v_syn\n")
    out = _run(monkeypatch, capsys, "inspect", "--artifacts-dir", str(tmp_path))
    assert out == f"Manifest not found for version v_syn at {tmp_path / 'v_syn' / 'manifest.json'}\n"


def test_inspect_prints_the_active_manifest(tmp_path: Path, monkeypatch, capsys) -> None:
    (tmp_path / "active_version.txt").write_text("v_syn")
    (tmp_path / "v_syn").mkdir()
    (tmp_path / "v_syn" / "manifest.json").write_text(json.dumps({"artifact_version": "v_syn", "n": 3}))
    out = _run(monkeypatch, capsys, "inspect", "--artifacts-dir", str(tmp_path))
    bar = "=" * 56
    expected = json.dumps({"artifact_version": "v_syn", "n": 3}, indent=2)
    assert out == f"\n{bar}\nExoSignal Artifact Manifest: v_syn\n{bar}\n{expected}\n"


def test_inspect_an_explicit_version(tmp_path: Path, monkeypatch, capsys) -> None:
    (tmp_path / "v_other").mkdir()
    (tmp_path / "v_other" / "manifest.json").write_text("{}")
    out = _run(monkeypatch, capsys, "inspect", "--version", "v_other", "--artifacts-dir", str(tmp_path))
    assert "ExoSignal Artifact Manifest: v_other" in out and out.endswith("{}\n")


# ── ltr ──────────────────────────────────────────────────────────────────────────────────────────────

_IMPORTANCE = {
    "top_features": [
        {"feature": "tsm_log", "gain": 12.34, "gain_percentage": 41.5, "split_count": 7},
        {"feature": "esi", "gain": 3.0, "gain_percentage": 8.25},
    ]
}


def test_ltr_without_an_active_version(tmp_path: Path, monkeypatch, capsys) -> None:
    out = _run(monkeypatch, capsys, "ltr", "--artifacts-dir", str(tmp_path))
    assert out == "No active artifact version found.\n"


def test_ltr_without_an_importance_file(tmp_path: Path, monkeypatch, capsys) -> None:
    (tmp_path / "active_version.txt").write_text("v_syn")
    out = _run(monkeypatch, capsys, "ltr", "--artifacts-dir", str(tmp_path))
    assert out == "LTR feature importance not found for version v_syn\n"


def _ltr_lines(version: str) -> str:
    bar = "=" * 56
    first = f"Feature: {'tsm_log':<26} | Gain: {12.34:<9.1f} | Attribution: {41.5:>5.2f}% | Splits: 7"
    second = f"Feature: {'esi':<26} | Gain: {3.0:<9.1f} | Attribution: {8.25:>5.2f}%"
    return f"\n{bar}\nExoSignal Ranker feature importance ({version})\n{bar}\n{first}\n{second}\n"


def test_ltr_prints_the_version_importance(tmp_path: Path, monkeypatch, capsys) -> None:
    (tmp_path / "v_syn").mkdir()
    (tmp_path / "v_syn" / "ltr_feature_importance.json").write_text(json.dumps(_IMPORTANCE))
    out = _run(monkeypatch, capsys, "ltr", "--version", "v_syn", "--artifacts-dir", str(tmp_path))
    assert out == _ltr_lines("v_syn")


def test_ltr_falls_back_to_the_root_importance_file(tmp_path: Path, monkeypatch, capsys) -> None:
    (tmp_path / "ltr_feature_importance.json").write_text(json.dumps(_IMPORTANCE))
    out = _run(monkeypatch, capsys, "ltr", "--version", "v_none", "--artifacts-dir", str(tmp_path))
    assert out == _ltr_lines("v_none")


# ── build dispatch ───────────────────────────────────────────────────────────────────────────────────


def test_build_passes_its_arguments(tmp_path: Path, monkeypatch, capsys) -> None:
    calls: List[Dict[str, Any]] = []
    monkeypatch.setattr(pipeline, "build_artifacts", lambda **kw: calls.append(kw))
    _run(monkeypatch, capsys, "build", "--version", "v_x", "--raw-path", "r.csv", "--artifacts-dir", str(tmp_path))
    assert calls == [{"version": "v_x", "raw_path": "r.csv", "artifacts_dir": tmp_path}]


# ── evaluate ─────────────────────────────────────────────────────────────────────────────────────────

_REPORT = {
    "leaderboard": [
        {
            "model_name": "Syn",
            "ap": 0.5,
            "ap_std": 0.125,
            "ndcg@25": 0.25,
            "precision@10": 0.3,
            "paired_vs_tsm_ap": {"statement": "tie"},
        }
    ],
    "secondary_protocol": {
        "hosts_evaluated": 4,
        "models": [
            {
                "model_name": "Syn",
                "median_rank": 2.0,
                "pct_in_top_1_pct": 10.0,
                "pct_in_top_5_pct": 20.0,
                "pct_in_top_10_pct": 30.0,
            }
        ],
    },
    "temporal_sanity_check": {
        "protocol_name": "temporal",
        "caveat": "synthetic",
        "leaderboard": [{"model_name": "Syn", "precision@10": 0.1, "ndcg@10": 0.2, "map": 0.3, "pr_auc": 0.4}],
    },
}


def test_evaluate_prints_the_three_protocols(tmp_path: Path, monkeypatch, capsys) -> None:
    import app.services.data_processor as data_processor

    seen: Dict[str, Any] = {}

    class _Processor:
        def get_processed_data(self) -> str:
            return "frame"

    def run_benchmark(_self: Any, df: Any, eval_split: str) -> Dict[str, Any]:
        seen["run"] = (df, eval_split)
        return _REPORT

    def save_report(_self: Any, report: Any, directory: Path) -> None:
        seen["save"] = (report, directory)

    monkeypatch.setattr(data_processor, "get_data_processor", lambda: _Processor())
    monkeypatch.setattr(RankingBenchmarkSuite, "run_benchmark", run_benchmark)
    monkeypatch.setattr(RankingBenchmarkSuite, "save_report", save_report)
    out = _run(monkeypatch, capsys, "evaluate", "--split", "val", "--artifacts-dir", str(tmp_path))
    assert seen == {"run": ("frame", "val"), "save": (_REPORT, tmp_path)}
    assert (
        f"Model: {'Syn':<38} | AP: 0.5000 ± 0.1250 | NDCG@25: 0.2500 | P@10: 0.3000 | vs TSM: tie" in out.splitlines()
    )
    assert "Secondary Protocol: Leave-One-Host-Out (LOHO, 4 Hosts)" in out
    assert (
        f"Model: {'Syn':<38} | Median Rank: {2.0:>5.1f} | Top 1%: {10.0:>5.1f}% | Top 5%: {20.0:>5.1f}% | "
        f"Top 10%: {30.0:>5.1f}%" in out.splitlines()
    )
    assert "Sanity Check: TEMPORAL" in out and "Notice: synthetic" in out
    assert f"Model: {'Syn':<38} | P@10: 0.1000 | NDCG@10: 0.2000 | MAP: 0.3000 | PR-AUC: 0.4000" in out.splitlines()


# ── registry ─────────────────────────────────────────────────────────────────────────────────────────


def _register(root: Path, version: str, metrics: Dict[str, Any]) -> None:
    (root / version).mkdir(parents=True)
    model, parquet = root / version / "ltr_model.joblib", root / version / "planets.parquet"
    model.write_bytes(f"SYNTHETIC model {version}".encode())
    parquet.write_bytes(f"SYNTHETIC parquet {version}".encode())
    ModelRegistry(artifacts_dir=str(root)).register_version(version, str(model), str(parquet), {}, metrics)


def test_registry_list_when_empty(tmp_path: Path, monkeypatch, capsys) -> None:
    out = _run(monkeypatch, capsys, "registry", "list", "--artifacts-dir", str(tmp_path))
    assert out == "No versions registered in the model registry.\n"


def test_registry_list_prints_one_row_per_version(tmp_path: Path, monkeypatch, capsys) -> None:
    _register(tmp_path, "v_a", {"ndcg@10": 0.5, "map": 0.25})
    _register(tmp_path, "v_b", {})
    ModelRegistry(artifacts_dir=str(tmp_path)).promote("v_a")
    out = _run(monkeypatch, capsys, "registry", "list", "--artifacts-dir", str(tmp_path)).splitlines()
    assert out[1] == f"{'Version':<20} {'Status':<14} {'NDCG@10':<10} {'MAP':<10} {'Registered':<22}"
    assert out[2] == "-" * 80
    rows = {line.split()[0]: line.split()[1:4] for line in out[3:]}
    assert rows == {"v_a": ["production", "0.5000", "0.2500"], "v_b": ["registered", "N/A", "N/A"]}


def test_registry_validate_without_any_version(tmp_path: Path, monkeypatch, capsys) -> None:
    out = _run(monkeypatch, capsys, "registry", "validate", "--artifacts-dir", str(tmp_path))
    assert out == "No version specified and no active version found.\n"


def test_registry_validate_the_active_version(tmp_path: Path, monkeypatch, capsys) -> None:
    _register(tmp_path, "v_a", {})
    ModelRegistry(artifacts_dir=str(tmp_path)).promote("v_a")
    out = _run(monkeypatch, capsys, "registry", "validate", "--artifacts-dir", str(tmp_path))
    result = json.loads(out)
    assert result["valid"] is True and result["version"] == "v_a"
    assert {k: v["status"] for k, v in result["checks"].items()} == {"model": "OK", "parquet": "OK"}


def test_registry_compare_needs_both_versions(tmp_path: Path, monkeypatch, capsys) -> None:
    out = _run(monkeypatch, capsys, "registry", "compare", "--version-a", "v_a", "--artifacts-dir", str(tmp_path))
    assert out == "Both --version-a and --version-b are required for compare.\n"


def test_registry_compare_prints_the_metric_comparison(tmp_path: Path, monkeypatch, capsys) -> None:
    _register(tmp_path, "v_a", {"map": 0.5})
    _register(tmp_path, "v_b", {"map": 0.25})
    argv = ("registry", "compare", "--version-a", "v_a", "--version-b", "v_b", "--artifacts-dir", str(tmp_path))
    out = _run(monkeypatch, capsys, *argv)
    assert json.loads(out) == {
        "version_a": "v_a",
        "version_b": "v_b",
        "metric_comparison": {"map": {"v_a": 0.5, "v_b": 0.25, "delta": 0.25, "winner": "v_a"}},
    }


REGISTRY_CLI_ROLLBACK = "use: python -m app.registry_cli rollback --expected-active <version> --registry-dir <dir>"


def test_registry_rollback_without_history_refuses_and_names_the_safe_command(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    # Decision D2-Q3: this entry point rolled back without compare-and-swap; it now refuses (exit 2).
    with pytest.raises(SystemExit) as stopped:
        _run(monkeypatch, capsys, "registry", "rollback", "--artifacts-dir", str(tmp_path))
    assert stopped.value.code == 2
    assert capsys.readouterr().err.strip() == REGISTRY_CLI_ROLLBACK
    assert not (tmp_path / "active_version.txt").exists()


def test_registry_rollback_refuses_and_changes_nothing(tmp_path: Path, monkeypatch, capsys) -> None:
    _register(tmp_path, "v_a", {})
    _register(tmp_path, "v_b", {})
    registry = ModelRegistry(artifacts_dir=str(tmp_path))
    registry.promote("v_a")
    registry.promote("v_b")
    history = (tmp_path / "promotion_history.jsonl").read_bytes()
    with pytest.raises(SystemExit) as stopped:
        _run(monkeypatch, capsys, "registry", "rollback", "--reason", "r", "--artifacts-dir", str(tmp_path))
    assert stopped.value.code == 2
    assert capsys.readouterr().err.strip() == REGISTRY_CLI_ROLLBACK
    assert (tmp_path / "active_version.txt").read_text() == "v_b"
    assert (tmp_path / "promotion_history.jsonl").read_bytes() == history
    assert registry.promotion_history()[-1]["to_version"] == "v_b"

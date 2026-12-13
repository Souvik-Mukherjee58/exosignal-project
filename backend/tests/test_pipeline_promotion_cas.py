"""The build's own promotion uses compare-and-swap (decision D2-Q3; docs/design/d2-safe-promotion.md).

The build reads the active version when it starts and promotes its new version only if that is still the active
one when it finishes; otherwise the new version is registered but not promoted (the build's registry step is
non-fatal) and the version someone else promoted meanwhile stays active.
"""

from pathlib import Path
from types import SimpleNamespace

from app.ml.model_registry import ModelRegistry
from app.pipeline_outputs import register_and_promote

# SYNTHETIC TEST DATA: a stand-in for the trained model's metadata and an empty benchmark report.
MODEL = SimpleNamespace(
    training_metadata={"algorithm": "synthetic"}, model_type="synthetic", hyperparameters={}, feature_importances={}
)
BENCH = {"leaderboard": [], "evaluation_split": "synthetic"}


def _version(artifacts: Path, version: str) -> None:
    (artifacts / version).mkdir(parents=True)
    (artifacts / version / "ltr_model.joblib").write_bytes(f"SYNTHETIC TEST DATA model {version}".encode())
    (artifacts / version / "planets.parquet").write_bytes(f"SYNTHETIC TEST DATA parquet {version}".encode())


def _build_finishes(artifacts: Path, version: str, expected_active: str) -> None:
    register_and_promote(
        artifacts_dir=artifacts,
        version=version,
        ltr_model_path=artifacts / version / "ltr_model.joblib",
        parquet_path=artifacts / version / "planets.parquet",
        prod_model=MODEL,  # type: ignore[arg-type]
        bench_report=BENCH,
        total_planets=0,
        raw_rows=0,
        raw_hash="0" * 64,
        expected_active=expected_active,
    )


def _registry(tmp_path: Path) -> Path:
    artifacts = tmp_path / "artifacts"
    for version in ("v_old", "v_other", "v_new"):
        _version(artifacts, version)
    (artifacts / "active_version.txt").write_text("v_old")
    reg = ModelRegistry(artifacts_dir=str(artifacts))
    for version in ("v_old", "v_other"):
        reg.register_version(
            version, str(artifacts / version / "ltr_model.joblib"), str(artifacts / version / "planets.parquet"), {}, {}
        )
    return artifacts


def test_a_build_promotes_when_the_active_version_is_unchanged(tmp_path: Path) -> None:
    artifacts = _registry(tmp_path)
    _build_finishes(artifacts, "v_new", expected_active="v_old")
    assert (artifacts / "active_version.txt").read_text() == "v_new"


def test_a_build_does_not_promote_over_a_version_promoted_meanwhile(tmp_path: Path, capsys) -> None:
    artifacts = _registry(tmp_path)
    ModelRegistry(artifacts_dir=str(artifacts)).promote("v_other", expected_active="v_old")  # during the build
    _build_finishes(artifacts, "v_new", expected_active="v_old")
    assert (artifacts / "active_version.txt").read_text() == "v_other"
    out = capsys.readouterr().out
    assert "Build v_new is registered but NOT promoted: the active version changed from v_old to v_other" in out
    assert ModelRegistry(artifacts_dir=str(artifacts)).get_version("v_new") is not None  # registered


def test_the_build_expects_the_version_that_was_active_when_it_started(tmp_path: Path, monkeypatch) -> None:
    from app.pipeline import build_artifacts

    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    (artifacts / "active_version.txt").write_text("v_previous")
    seen = []

    def record(self, version: str, reason: str = "", actor: str = "", expected_active=None) -> None:
        seen.append((version, expected_active))

    monkeypatch.setattr(ModelRegistry, "promote", record)
    raw = Path(__file__).parent / "fixtures" / "fixture_raw_archive.csv"
    build_artifacts(version="v1_ci_fixture", raw_path=str(raw), artifacts_dir=artifacts)
    assert seen == [("v1_ci_fixture", "v_previous")]


def test_a_build_conflict_is_a_warning_naming_both_versions(tmp_path: Path, capsys, caplog) -> None:
    artifacts = _registry(tmp_path)
    ModelRegistry(artifacts_dir=str(artifacts)).promote("v_other", expected_active="v_old")  # during the build
    with caplog.at_level("WARNING", logger="app.pipeline"):
        _build_finishes(artifacts, "v_new", expected_active="v_old")
    expected = (
        "Build v_new is registered but NOT promoted: the active version changed from v_old to v_other during the "
        f"build; promote it with: python -m app.registry_cli promote v_new --expected-active v_other --registry-dir {artifacts}"
    )
    warnings = [r.getMessage() for r in caplog.records if r.levelname == "WARNING"]
    assert expected in warnings
    assert f"[WARNING] {expected}" in capsys.readouterr().out
    assert (artifacts / "active_version.txt").read_text() == "v_other"

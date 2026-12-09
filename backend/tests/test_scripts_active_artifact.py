"""Scripts find the active artifact through app.artifacts.resolve_active_artifact, so they fail closed.

Before, each script read active_version.txt itself and fell back to whatever it found: another version's file (a
glob), a root copy, or a path outside the artifacts directory. A script must never report on a version that is not
the active one. SYNTHETIC TEST DATA: every artifact directory and file here is made up in tmp_path.
"""

import importlib
import json
import sys
from pathlib import Path

import pytest

from app.artifacts import ArtifactResolutionError
from app.integrity import sha256_file

SCRIPTS_DIR = Path(__file__).resolve().parent.parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

readme = importlib.import_module("render_readme_results")
loadtest = importlib.import_module("render_loadtest_report")
gate = importlib.import_module("ci_benchmark_gate")
reproduce = importlib.import_module("reproduce_artifact")
nested = importlib.import_module("generate_nested_cv")
mast = importlib.import_module("build_jwst_labels_from_mast")


def _artifacts(root: Path, pointer: str | None, versions: dict[str, list[str]]) -> Path:
    """root/backend/artifacts with the given pointer and version directories holding the named files."""
    art = root / "backend" / "artifacts"
    art.mkdir(parents=True)
    for version, files in versions.items():
        (art / version).mkdir(parents=True, exist_ok=True)
        for name in files:
            (art / version / name).write_text(json.dumps({"version": version}), encoding="utf-8")
    if pointer is not None:
        (art / "active_version.txt").write_text(pointer, encoding="utf-8")
    return art


BROKEN = {
    "missing pointer": (None, {"vB": ["evaluation.json", "manifest.json"]}),
    "pointer outside the directory": ("../vOUT", {"vB": ["evaluation.json", "manifest.json"]}),
    "pointer to a missing directory": ("vGONE", {"vB": ["evaluation.json", "manifest.json"]}),
    "active version lacks the file": ("vA", {"vA": [], "vB": ["evaluation.json", "manifest.json"]}),
}


@pytest.mark.parametrize("case", BROKEN)
def test_readme_renderer_never_reads_another_version(tmp_path: Path, case: str) -> None:
    pointer, versions = BROKEN[case]
    _artifacts(tmp_path, pointer, versions)
    with pytest.raises(ArtifactResolutionError):
        readme.find_evaluation_json(tmp_path)


@pytest.mark.parametrize("case", BROKEN)
def test_loadtest_report_never_reads_another_version(tmp_path: Path, case: str) -> None:
    pointer, versions = BROKEN[case]
    _artifacts(tmp_path, pointer, versions)
    with pytest.raises(ArtifactResolutionError):
        loadtest.find_manifest(tmp_path)


@pytest.mark.parametrize("case", BROKEN)
def test_benchmark_gate_reports_an_unresolvable_artifact(tmp_path: Path, case: str) -> None:
    pointer, versions = BROKEN[case]
    _artifacts(tmp_path, pointer, versions)
    errors = gate.validate_committed_report(tmp_path / "backend")
    assert len(errors) == 1 and errors[0].startswith("active artifact: ")


@pytest.mark.parametrize("case", BROKEN)
def test_reproduce_and_nested_cv_refuse_an_unresolvable_artifact(tmp_path: Path, case: str) -> None:
    pointer, versions = BROKEN[case]
    art = _artifacts(tmp_path, pointer, versions)
    with pytest.raises(ArtifactResolutionError):
        reproduce.active_version_dir(art)
    with pytest.raises(ArtifactResolutionError):
        nested.active_evaluation_json(tmp_path)


def test_a_valid_pointer_gives_the_active_version_files(tmp_path: Path) -> None:
    files = ["evaluation.json", "manifest.json", "planets.parquet", "ltr_model.joblib"]
    art = _artifacts(tmp_path, "vA", {"vA": files, "vB": ["evaluation.json"]})
    model_hash = sha256_file(art / "vA" / "ltr_model.joblib")  # the real hash of the SYNTHETIC model file
    entry = {"version": "vA", "artifacts": {"model": {"sha256": model_hash}}}
    (art / "vA" / "registry_entry.json").write_text(json.dumps(entry), encoding="utf-8")
    assert readme.find_evaluation_json(tmp_path) == (art / "vA" / "evaluation.json").resolve()
    assert loadtest.find_manifest(tmp_path) == (art / "vA" / "manifest.json").resolve()
    assert reproduce.active_version_dir(art) == (art / "vA").resolve()
    assert nested.active_evaluation_json(tmp_path) == (art / "vA" / "evaluation.json").resolve()


def test_an_explicit_path_argument_still_wins(tmp_path: Path) -> None:
    given = tmp_path / "given.json"
    given.write_text("{}", encoding="utf-8")
    _artifacts(tmp_path, None, {})
    assert readme.find_evaluation_json(tmp_path, str(given)) == given
    assert loadtest.find_manifest(tmp_path, str(given)) == given


def test_label_builder_ignores_a_pointer_outside_the_artifacts(tmp_path: Path, monkeypatch) -> None:
    import pandas as pd

    _artifacts(tmp_path, "../vOUT", {})
    outside = tmp_path / "backend" / "vOUT"
    outside.mkdir()
    pd.DataFrame({"planet_name": ["SYN b"], "eligible_for_transmission": [True]}).to_parquet(
        outside / "planets.parquet"
    )
    monkeypatch.setattr(mast, "REPO_ROOT", tmp_path)
    assert mast.load_eligible_planets(None) is None  # no valid catalog: nothing read from outside

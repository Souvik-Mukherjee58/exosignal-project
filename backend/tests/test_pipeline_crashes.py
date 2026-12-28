"""A build that is killed never damages the version being served, and running it again gives the same bytes
(docs/design/d5-pipeline-crash-safety.md).

Real processes: tests/pipeline_child.py runs the real pipeline on the small fixture and dies at a chosen point.
Hashes are compared between runs of this test; none is written here.
"""

import hashlib
import json
import os
import pickle
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List

import pytest
from pipeline_child import AFTER_COMPLETE, BEFORE_COMPLETE, CRASH

from app import pipeline
from app.artifacts import resolve_active_artifact, verify_required_pickles
from app.services.query_engine import CatalogQueryEngine

CHILD = Path(__file__).with_name("pipeline_child.py")
RAW = Path(__file__).parent / "fixtures" / "fixture_raw_archive.csv"
# Records of when and where a version was built; everything else is the artifact.
RECORDS = {"manifest.json", "registry_entry.json"}


@dataclass
class Reference:
    artifacts: Path  # v_live, built and promoted by the real pipeline, without a crash
    report: Path


def _hashes(directory: Path) -> Dict[str, str]:
    return {
        str(p.relative_to(directory)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(directory.rglob("*"))
        if p.is_file()
    }


def _content(version_dir: Path) -> Dict[str, str]:
    return {name: digest for name, digest in _hashes(version_dir).items() if name not in RECORDS}


def _published(artifacts: Path) -> Dict[str, str]:
    """Everything in the artifacts directory except the private build directory."""
    return {name: digest for name, digest in _hashes(artifacts).items() if not name.startswith(".build")}


@pytest.fixture(scope="module")
def reference(tmp_path_factory) -> Reference:
    root = tmp_path_factory.mktemp("reference")
    captured: List[Any] = []
    real = pipeline.RankingBenchmarkSuite.run_benchmark

    def capture(self: Any, *args: Any, **kwargs: Any) -> Any:
        captured.append(real(self, *args, **kwargs))
        return captured[-1]

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(pipeline.RankingBenchmarkSuite, "run_benchmark", capture)
        pipeline.build_artifacts(version="v_live", raw_path=str(RAW), artifacts_dir=root / "artifacts")
    (root / "report.pickle").write_bytes(pickle.dumps(captured[-1]))
    return Reference(root / "artifacts", root / "report.pickle")


@pytest.fixture
def artifacts(reference: Reference, tmp_path: Path) -> Path:
    return Path(shutil.copytree(reference.artifacts, tmp_path / "artifacts"))


def _build(reference: Reference, artifacts: Path, version: str, point: str = "none") -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(CHILD), str(artifacts), version, str(RAW), str(reference.report), point],
        env=dict(os.environ, PYTHONIOENCODING="utf-8"),
        cwd=CHILD.parents[1],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=300,
    )


def _assert_servable(artifacts: Path, version: str) -> None:
    """What the app does at startup: resolve the pointer, check the pickles, load the catalog."""
    artifact = resolve_active_artifact(artifacts)
    assert artifact.version == version
    verify_required_pickles(artifact)
    engine = CatalogQueryEngine(artifact=artifact)
    assert engine.count_records() > 0
    engine.close()


@pytest.mark.parametrize("point", [*BEFORE_COMPLETE, *AFTER_COMPLETE])
def test_a_killed_build_leaves_the_live_version_intact_and_a_rerun_completes_it(
    reference: Reference, artifacts: Path, point: str
) -> None:
    before = _hashes(artifacts / "v_live")
    killed = _build(reference, artifacts, "v_new", point)
    assert killed.returncode == CRASH, killed.stderr

    assert _hashes(artifacts / "v_live") == before
    _assert_servable(artifacts, "v_new" if point == "after_promote" else "v_live")
    if point in BEFORE_COMPLETE:
        assert not (artifacts / "v_new").exists()  # a version directory is complete or absent, never half-written

    rerun = _build(reference, artifacts, "v_new")
    assert rerun.returncode == 0, rerun.stderr
    _assert_servable(artifacts, "v_new")
    assert _content(artifacts / "v_new") == _content(reference.artifacts / "v_live")  # same input, same bytes
    manifests = [json.loads((d / "manifest.json").read_text()) for d in (artifacts / "v_new", artifacts / "v_live")]
    assert manifests[0]["files"] == manifests[1]["files"] == _content(artifacts / "v_new")
    assert _hashes(artifacts / "v_live") == before


@pytest.mark.parametrize("point", BEFORE_COMPLETE)
def test_a_killed_rebuild_of_the_live_version_itself_leaves_it_intact(
    reference: Reference, artifacts: Path, point: str
) -> None:
    """The default version name is the date, so a second build on the day of a release names the live version."""
    before = _hashes(artifacts / "v_live")
    killed = _build(reference, artifacts, "v_live", point)
    assert killed.returncode == CRASH, killed.stderr
    assert _hashes(artifacts / "v_live") == before
    _assert_servable(artifacts, "v_live")


def test_rebuilding_the_live_version_from_the_same_input_changes_nothing(reference: Reference, artifacts: Path) -> None:
    before = _content(artifacts / "v_live")
    rebuilt = _build(reference, artifacts, "v_live")
    assert rebuilt.returncode == 0, rebuilt.stderr
    assert _content(artifacts / "v_live") == before
    _assert_servable(artifacts, "v_live")


def test_rebuilding_a_version_from_other_input_is_refused(
    reference: Reference, artifacts: Path, tmp_path: Path
) -> None:
    """A version's content never changes once it exists: the same name must not mean two catalogs."""
    lines = RAW.read_text(encoding="utf-8").splitlines(keepends=True)
    other = tmp_path / "other.csv"
    other.write_text("".join(lines[:-1]), encoding="utf-8")  # SYNTHETIC TEST DATA: the fixture without its last row
    before = _published(artifacts)
    refused = subprocess.run(
        [sys.executable, str(CHILD), str(artifacts), "v_live", str(other), str(reference.report), "none"],
        env=dict(os.environ, PYTHONIOENCODING="utf-8"),
        cwd=CHILD.parents[1],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=300,
    )
    assert refused.returncode != 0
    assert "already exists with other content" in refused.stderr
    assert _published(artifacts) == before

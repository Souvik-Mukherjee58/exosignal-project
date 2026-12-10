"""The app serves exactly the version named by active_version.txt, or it refuses to start.

There is no glob for "any version directory", no legacy processed path, no ARTIFACT_VERSION override and no
root-level fallback for optional files. All fixtures are SYNTHETIC TEST DATA built in tmp_path; the engine tests
copy the served catalog into it because DuckDB needs a real Parquet file.
"""

import hashlib
import json
import logging
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any, Iterator, List, Optional

import pytest
from fastapi.testclient import TestClient
from hypothesis import given, settings
from hypothesis import strategies as st

from app import artifacts as artifacts_module
from app.artifacts import (
    REQUIRED_FILES,
    ActiveArtifact,
    ArtifactResolutionError,
    resolve_active_artifact,
)
from app.config import settings as app_settings
from app.main import app
from app.ml.explainability import SHAPExplainer
from app.ml.ltr_model import PriorityRanker
from app.ml.model_registry import ModelRegistry
from app.ml.registry_reads import POINTER_FILE
from app.services.query_engine import CatalogQueryEngine

BACKEND = Path(__file__).resolve().parent.parent
COMMITTED = BACKEND / "artifacts"
COMMITTED_VERSION = (COMMITTED / POINTER_FILE).read_text(encoding="utf-8").strip()
SYNTHETIC = b"SYNTHETIC TEST DATA"
SYNTHETIC_SHA256 = hashlib.sha256(SYNTHETIC).hexdigest()
ABSOLUTE_PATH = re.compile(r"[A-Za-z]:[\\/]|/(?:app|home|tmp|Users|var|private)/")
PROPERTY = settings(derandomize=True, max_examples=100, deadline=None, database=None)


def make_artifacts(
    root: Path, versions: Any = ("v1",), pointer: Optional[str] = "v1", files: Any = REQUIRED_FILES
) -> Path:
    """An artifacts directory of SYNTHETIC TEST DATA; pointer=None writes no pointer file.

    A version holding the model also gets the registry_entry.json the registry would write: its SHA-256.
    """
    artifacts = root / "artifacts"
    for version in versions:
        (artifacts / version).mkdir(parents=True)
        for name in files:
            (artifacts / version / name).write_bytes(SYNTHETIC)
        if "ltr_model.joblib" in files:
            entry = {"version": version, "artifacts": {"model": {"sha256": SYNTHETIC_SHA256}, "parquet": {}}}
            (artifacts / version / "registry_entry.json").write_text(json.dumps(entry), encoding="utf-8")
    if pointer is not None:
        (artifacts / POINTER_FILE).write_text(pointer, encoding="utf-8")
    return artifacts


def real_artifacts(root: Path, versions: Any, pointer: Optional[str]) -> Path:
    """Versions that hold a real catalog and model (copies of the committed ones), for the engine and the app."""
    artifacts = root / "artifacts"
    artifacts.mkdir()
    for version in versions:
        shutil.copytree(COMMITTED / COMMITTED_VERSION, artifacts / version)
    if pointer is not None:
        (artifacts / POINTER_FILE).write_text(pointer, encoding="utf-8")
    return artifacts


@pytest.fixture
def isolated(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """The engine and explainer singletons are restored afterwards, whatever a test did to them."""
    monkeypatch.setattr(CatalogQueryEngine, "_instance", None)
    monkeypatch.setattr(SHAPExplainer, "_instance", None)
    monkeypatch.setattr(SHAPExplainer, "_unavailable", None)
    yield
    leftover = CatalogQueryEngine._instance
    if leftover is not None and leftover.conn is not None:
        leftover.close()


def serve(monkeypatch: pytest.MonkeyPatch, artifacts: Path) -> None:
    monkeypatch.setattr(app_settings, "ARTIFACTS_DIR", artifacts)


# ── 1. a valid pointer ─────────────────────────────────────────────────────────────────────────────────────


def test_a_valid_pointer_returns_its_version_and_its_files(tmp_path: Path) -> None:
    artifacts = make_artifacts(tmp_path, versions=("v1", "v2"), pointer="v2")
    result = resolve_active_artifact(artifacts)
    assert isinstance(result, ActiveArtifact)
    assert result.version == "v2"
    assert result.file("planets.parquet") == (artifacts / "v2" / "planets.parquet").resolve()
    assert result.file("ltr_model.joblib") == (artifacts / "v2" / "ltr_model.joblib").resolve()


def test_a_trailing_newline_is_accepted_as_every_reader_of_the_pointer_does(tmp_path: Path) -> None:
    artifacts = make_artifacts(tmp_path, pointer="v1\n")
    assert resolve_active_artifact(artifacts).version == "v1"


def test_the_pointer_is_written_by_the_registry_without_a_newline_and_resolves(tmp_path: Path) -> None:
    artifacts = make_artifacts(tmp_path, versions=("v1", "v2"), pointer="v1")
    registry = ModelRegistry(artifacts_dir=str(artifacts))
    for version in ("v1", "v2"):
        registry.register_version(
            version, str(artifacts / version / "ltr_model.joblib"), str(artifacts / version / "planets.parquet"), {}, {}
        )
    registry.promote("v2")
    assert (artifacts / POINTER_FILE).read_bytes() == b"v2"
    assert resolve_active_artifact(artifacts).version == "v2"


def test_only_the_files_asked_for_are_required(tmp_path: Path) -> None:
    artifacts = make_artifacts(tmp_path, files=("planets.parquet",))
    result = resolve_active_artifact(artifacts, require=("planets.parquet",))
    assert result.file("planets.parquet").name == "planets.parquet"
    with pytest.raises(ArtifactResolutionError, match="ltr_model.joblib"):
        result.file("ltr_model.joblib")  # later asks are answered from the same version directory
    with pytest.raises(ArtifactResolutionError, match="ltr_model.joblib"):
        resolve_active_artifact(artifacts)


# ── 2 and 3. no glob, no legacy path ───────────────────────────────────────────────────────────────────────


def test_a_missing_pointer_is_an_error_even_when_version_directories_exist(tmp_path: Path) -> None:
    artifacts = make_artifacts(tmp_path, versions=("v1", "v2"), pointer=None)
    with pytest.raises(ArtifactResolutionError, match=POINTER_FILE):
        resolve_active_artifact(artifacts)


def test_a_missing_pointer_is_an_error_even_when_a_legacy_catalog_exists(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    legacy = tmp_path / "processed"
    legacy.mkdir()
    (legacy / "planets.parquet").write_bytes(SYNTHETIC)
    monkeypatch.setattr(app_settings, "PROCESSED_DATA_DIR", legacy)
    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    with pytest.raises(ArtifactResolutionError, match=POINTER_FILE):
        resolve_active_artifact(artifacts)
    with pytest.raises(ArtifactResolutionError):
        CatalogQueryEngine(artifacts_dir=str(artifacts))


def test_the_engine_does_not_pick_the_newest_version_when_there_is_no_pointer(tmp_path: Path, isolated: None) -> None:
    artifacts = real_artifacts(tmp_path, versions=("v1", "v2"), pointer=None)
    with pytest.raises(ArtifactResolutionError, match=POINTER_FILE):
        CatalogQueryEngine(artifacts_dir=str(artifacts))


def test_the_ranker_and_the_explainer_do_not_search_either(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, isolated: None
) -> None:
    serve(monkeypatch, make_artifacts(tmp_path, versions=("v1", "v2"), pointer=None))
    with pytest.raises(ArtifactResolutionError):
        PriorityRanker.load()
    with pytest.raises(ArtifactResolutionError):
        SHAPExplainer()


# ── 4. no "newest wins" ────────────────────────────────────────────────────────────────────────────────────


def test_the_pointer_names_the_older_of_two_versions_and_the_older_is_served(tmp_path: Path, isolated: None) -> None:
    artifacts = real_artifacts(tmp_path, versions=("v1_older", "v2_newer"), pointer="v1_older")
    assert resolve_active_artifact(artifacts).version == "v1_older"
    engine = CatalogQueryEngine(artifacts_dir=str(artifacts))
    try:
        assert engine.active_version == "v1_older"
        assert engine.parquet_path is not None and engine.parquet_path.parent.name == "v1_older"
    finally:
        engine.close()


# ── 5. empty pointers ──────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("content", ["", "   ", "\n", " \t\r\n "])
def test_an_empty_pointer_is_an_error(tmp_path: Path, content: str) -> None:
    artifacts = make_artifacts(tmp_path, pointer=content)
    with pytest.raises(ArtifactResolutionError, match="empty"):
        resolve_active_artifact(artifacts)


def test_a_pointer_that_is_not_text_is_an_error(tmp_path: Path) -> None:
    artifacts = make_artifacts(tmp_path)
    (artifacts / POINTER_FILE).write_bytes(b"\xff\xfe\x00v1")
    with pytest.raises(ArtifactResolutionError):
        resolve_active_artifact(artifacts)


# ── 6. path traversal ──────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("name", ["../outside", "..", ".", "a/b", "a\\b", "/etc", "C:\\Windows", "v1/../v1", ".hidden"])
def test_a_pointer_that_is_not_a_plain_name_is_an_error_and_reads_nothing_outside(tmp_path: Path, name: str) -> None:
    (tmp_path / "outside").mkdir()  # a complete version next to the artifacts directory, never to be read
    for required in REQUIRED_FILES:
        (tmp_path / "outside" / required).write_bytes(SYNTHETIC)
    artifacts = make_artifacts(tmp_path, versions=("v1",), pointer=name)
    with pytest.raises(ArtifactResolutionError):
        resolve_active_artifact(artifacts)


@pytest.mark.parametrize(
    "base, candidate, inside",
    [
        ("/srv/artifacts", "/srv/artifacts/v1", True),  # a child
        ("/srv/artifacts", "/srv/artifacts/a.b-c_d", True),
        ("/srv/artifacts", "/srv/artifacts/v1/../v2", True),  # ".." that stays inside: it is the child v2
        ("/srv/artifacts", "/srv/artifacts", False),  # the base itself
        ("/srv/artifacts", "/srv/other", False),  # a sibling
        ("/srv/artifacts", "/srv/artifacts2", False),  # a sibling whose name starts like the base
        ("/srv/artifacts", "/srv", False),  # the parent
        ("/srv/artifacts", "/srv/artifacts/v1/deeper", False),  # not a direct child
        ("/srv/artifacts", "/srv/artifacts/../other", False),  # leaves the base after ".." segments
        ("/srv/artifacts", "/srv/artifacts/v1/../../other", False),
        ("/srv/artifacts", "/other/artifacts/v1", False),  # the same names under another root
    ],
)
def test_containment_accepts_only_a_direct_child_of_the_artifacts_directory(
    base: str, candidate: str, inside: bool
) -> None:
    """Pure: plain paths, no filesystem, so it runs the same on every platform."""
    if inside:
        artifacts_module._ensure_inside(Path(base), Path(candidate), "version 'x'")
    else:
        with pytest.raises(ArtifactResolutionError, match="version 'x' resolves outside"):
            artifacts_module._ensure_inside(Path(base), Path(candidate), "version 'x'")


def test_a_version_that_resolves_outside_the_artifacts_directory_is_an_error_and_reads_nothing_outside(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """What a symlink pointing out of the directory does, without needing to create one (so it runs everywhere)."""
    outside = tmp_path / "outside"
    outside.mkdir()
    for name in REQUIRED_FILES:
        (outside / name).write_bytes(SYNTHETIC)  # a complete version, there, that must never be read
    artifacts = make_artifacts(tmp_path, versions=("linked",), pointer="linked")
    real = artifacts_module._real

    def resolve_elsewhere(path: Path) -> Path:
        return outside if path.name == "linked" else real(path)

    asked: List[str] = []
    monkeypatch.setattr(artifacts_module, "_real", resolve_elsewhere)
    monkeypatch.setattr(ActiveArtifact, "file", lambda self, name: asked.append(name))  # any read would land here
    with pytest.raises(ArtifactResolutionError) as caught:
        resolve_active_artifact(artifacts)
    message = str(caught.value)
    assert "linked" in message and "outside" in message
    assert str(tmp_path) not in message and not ABSOLUTE_PATH.search(message), message
    assert asked == []


# ── 7 and 8. missing directory, missing files ──────────────────────────────────────────────────────────────


def test_a_pointer_naming_a_missing_directory_is_an_error_that_names_the_version(tmp_path: Path) -> None:
    artifacts = make_artifacts(tmp_path, versions=("v1",), pointer="v_gone")
    with pytest.raises(ArtifactResolutionError, match="v_gone"):
        resolve_active_artifact(artifacts)


@pytest.mark.parametrize("missing", REQUIRED_FILES)
def test_each_required_file_missing_is_an_error_that_names_it(tmp_path: Path, missing: str) -> None:
    artifacts = make_artifacts(tmp_path)
    (artifacts / "v1" / missing).unlink()
    with pytest.raises(ArtifactResolutionError, match=re.escape(missing)):
        resolve_active_artifact(artifacts)


def test_a_required_file_that_is_a_directory_is_an_error(tmp_path: Path) -> None:
    artifacts = make_artifacts(tmp_path)
    (artifacts / "v1" / "planets.parquet").unlink()
    (artifacts / "v1" / "planets.parquet").mkdir()
    with pytest.raises(ArtifactResolutionError, match="planets.parquet"):
        resolve_active_artifact(artifacts)


@pytest.mark.parametrize("content", ["v1", "../outside", "", "v_gone"])
def test_the_messages_name_the_version_or_the_file_and_never_a_path(tmp_path: Path, content: str) -> None:
    artifacts = make_artifacts(tmp_path, pointer=content)
    (artifacts / "v1" / "ltr_model.joblib").unlink()
    with pytest.raises(ArtifactResolutionError) as caught:
        resolve_active_artifact(artifacts)
    message = str(caught.value)
    assert str(tmp_path) not in message and not ABSOLUTE_PATH.search(message), message


# ── ARTIFACT_VERSION is gone ───────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("value", ["v1", "v2", "v_unknown"])
def test_the_removed_artifact_version_variable_is_refused_not_ignored(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    artifacts = make_artifacts(tmp_path, versions=("v1", "v2"), pointer="v1")
    monkeypatch.setenv("ARTIFACT_VERSION", value)
    with pytest.raises(ArtifactResolutionError) as caught:
        resolve_active_artifact(artifacts)
    assert str(caught.value) == (
        "ARTIFACT_VERSION is no longer supported; the registry pointer (active_version.txt) chooses the version"
    )


def test_the_variable_does_not_fall_through_to_the_pointer_in_the_engine(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, isolated: None
) -> None:
    artifacts = real_artifacts(tmp_path, versions=("v1", "v2"), pointer="v1")
    monkeypatch.setenv("ARTIFACT_VERSION", "v2")
    with pytest.raises(ArtifactResolutionError, match="ARTIFACT_VERSION"):
        CatalogQueryEngine(artifacts_dir=str(artifacts))


# ── optional files come from the version directory only ────────────────────────────────────────────────────


def test_an_optional_json_file_at_the_root_is_not_read(tmp_path: Path, isolated: None) -> None:
    artifacts = real_artifacts(tmp_path, versions=("v1",), pointer="v1")
    (artifacts / "v1" / "manifest.json").unlink()
    (artifacts / "manifest.json").write_text('{"models": {"selected_production_model": "root"}}', encoding="utf-8")
    engine = CatalogQueryEngine(artifacts_dir=str(artifacts))
    try:
        assert engine.manifest == {}
    finally:
        engine.close()


def test_every_optional_json_the_engine_reads_is_in_the_committed_version_directory() -> None:
    for name in (
        "manifest.json",
        "precomputed_pca.json",
        "precomputed_stats.json",
        "ltr_feature_importance.json",
        "benchmark_report.json",
    ):
        assert (COMMITTED / COMMITTED_VERSION / name).is_file(), name


# ── 9. startup ─────────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("pointer", [None, "", "../outside", "v_gone"])
def test_the_app_refuses_to_start_with_a_bad_pointer_and_logs_why(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    isolated: None,
    pointer: Optional[str],
) -> None:
    artifacts = make_artifacts(tmp_path, versions=("v1",), pointer=pointer)
    serve(monkeypatch, artifacts)
    with caplog.at_level(logging.ERROR, logger="app.main"):
        with pytest.raises(ArtifactResolutionError) as caught:
            with TestClient(app):
                pytest.fail("the app started")
    errors = [r for r in caplog.records if r.levelno >= logging.ERROR and r.name == "app.main"]
    assert errors, "the refusal is logged at error level"
    assert str(artifacts) in errors[0].getMessage()  # the log names the directory; the HTTP responses never do
    assert str(artifacts) not in str(caught.value)


def test_the_app_refuses_to_start_while_the_removed_variable_is_set(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, isolated: None
) -> None:
    monkeypatch.setenv("ARTIFACT_VERSION", COMMITTED_VERSION)
    with caplog.at_level(logging.ERROR, logger="app.main"):
        with pytest.raises(ArtifactResolutionError, match="no longer supported"):
            with TestClient(app):
                pytest.fail("the app started")
    assert "ARTIFACT_VERSION" in caplog.text


def test_no_http_response_contains_a_filesystem_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, isolated: None
) -> None:
    artifacts = real_artifacts(tmp_path, versions=(COMMITTED_VERSION,), pointer=COMMITTED_VERSION)
    serve(monkeypatch, artifacts)
    with TestClient(app) as client:
        for path in ("/health", "/ready", "/api/v1/top-targets?limit=3", "/api/v1/models/registry/active"):
            body = client.get(path).text
            assert str(tmp_path) not in body and not ABSOLUTE_PATH.search(body), path


# ── 10. serving one version ────────────────────────────────────────────────────────────────────────────────


def test_a_promotion_after_startup_does_not_change_what_the_explainer_serves(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, isolated: None
) -> None:
    artifacts = real_artifacts(tmp_path, versions=(COMMITTED_VERSION, "v2_synthetic"), pointer=COMMITTED_VERSION)
    registry = ModelRegistry(artifacts_dir=str(artifacts))
    version_dir = artifacts / "v2_synthetic"
    registry.register_version(
        "v2_synthetic", str(version_dir / "ltr_model.joblib"), str(version_dir / "planets.parquet"), {}, {}
    )
    serve(monkeypatch, artifacts)
    with TestClient(app) as client:
        monkeypatch.setattr(SHAPExplainer, "_instance", None)  # as if the explainer loaded lazily, at first use
        registry.promote("v2_synthetic")
        explained = client.get("/api/v1/explain/TRAPPIST-1%20e")
        assert explained.status_code == 200
        active = client.get("/api/v1/models/registry/active").json()
    assert SHAPExplainer._instance is not None
    assert Path(SHAPExplainer._instance.model_path).parent.name == COMMITTED_VERSION
    assert active["active_version"] == "v2_synthetic"
    assert active["served_version"] == COMMITTED_VERSION
    assert active["serving_matches_pointer"] is False


def test_a_dropped_connection_reinitialises_on_the_startup_version_not_the_pointer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, isolated: None
) -> None:
    artifacts = real_artifacts(tmp_path, versions=("v1", "v2"), pointer="v1")
    serve(monkeypatch, artifacts)
    first = CatalogQueryEngine.get_instance()
    assert first.active_version == "v1"
    (artifacts / POINTER_FILE).write_text("v2", encoding="utf-8")  # a promotion while running
    assert first.conn is not None
    first.conn.close()
    first.conn = None
    second = CatalogQueryEngine.get_instance()
    assert second is not first
    assert second.active_version == "v1"


def test_a_dropped_connection_does_not_fail_over_when_the_pointer_has_broken(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, isolated: None
) -> None:
    artifacts = real_artifacts(tmp_path, versions=("v1",), pointer="v1")
    serve(monkeypatch, artifacts)
    first = CatalogQueryEngine.get_instance()
    (artifacts / POINTER_FILE).write_text("../outside", encoding="utf-8")
    assert first.conn is not None
    first.conn.close()
    first.conn = None
    assert CatalogQueryEngine.get_instance().active_version == "v1"


def test_an_explicit_reload_resolves_again_and_fails_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, isolated: None
) -> None:
    artifacts = real_artifacts(tmp_path, versions=("v1", "v2"), pointer="v1")
    serve(monkeypatch, artifacts)
    first = CatalogQueryEngine.get_instance()
    (artifacts / POINTER_FILE).write_text("v2", encoding="utf-8")
    assert CatalogQueryEngine.reload_instance().active_version == "v2"  # the operator asked for the new pointer
    (artifacts / POINTER_FILE).write_text("v_gone", encoding="utf-8")
    with pytest.raises(ArtifactResolutionError, match="v_gone"):
        CatalogQueryEngine.reload_instance()
    assert CatalogQueryEngine._instance is not None and CatalogQueryEngine._instance.active_version == "v2"
    assert first.active_version == "v1"


# ── 11. property: inside the directory or an ArtifactResolutionError, nothing else ─────────────────────────


@PROPERTY
@given(
    st.one_of(
        st.text(max_size=40),
        st.from_regex(r"[A-Za-z0-9][A-Za-z0-9._-]{0,20}", fullmatch=True),
        st.sampled_from(["v1", "v1\n", " v1 ", "../v1", "./v1", "v1/", "v1/..", "..\\v1", "V1", "v1\x00"]),
    )
)
def test_any_pointer_resolves_inside_the_artifacts_directory_or_raises_the_one_error(content: str) -> None:
    with tempfile.TemporaryDirectory() as raw:
        root = Path(raw)
        artifacts = make_artifacts(root, versions=("v1", "a.b-c_d"), pointer=None)
        make_artifacts(root / "sibling", versions=("v1",), pointer=None)
        try:
            (artifacts / POINTER_FILE).write_bytes(content.encode("utf-8", errors="surrogatepass"))
            result = resolve_active_artifact(artifacts)
        except ArtifactResolutionError:
            return
        inside = artifacts.resolve()
        assert result.version_dir.parent == inside
        for name in REQUIRED_FILES:
            assert result.file(name).is_relative_to(inside)


# ── 12. the model's SHA-256 comes from registry_entry.json, or the version is not served (ADR 0010) ───────────


def _write_entry(artifacts: Path, version: str, text: str) -> None:
    (artifacts / version / "registry_entry.json").write_text(text, encoding="utf-8")


def test_the_resolved_version_carries_the_recorded_hash_of_the_model(tmp_path: Path) -> None:
    result = resolve_active_artifact(make_artifacts(tmp_path))
    assert result.expected_sha256("ltr_model.joblib") == SYNTHETIC_SHA256


def test_a_version_without_registry_entry_json_is_not_served(tmp_path: Path) -> None:
    artifacts = make_artifacts(tmp_path)
    (artifacts / "v1" / "registry_entry.json").unlink()
    with pytest.raises(ArtifactResolutionError) as caught:
        resolve_active_artifact(artifacts)
    assert (
        str(caught.value) == "version 'v1' has no registry_entry.json, so the SHA-256 of 'ltr_model.joblib' is unknown"
    )


@pytest.mark.parametrize(
    "text,message",
    [
        ("{ not json", "registry_entry.json of version 'v1' cannot be read as JSON"),
        (
            "[]",
            "registry_entry.json of version 'v1' records no SHA-256 for 'ltr_model.joblib' (artifacts.model.sha256)",
        ),
        (
            '{"artifacts": {}}',
            "registry_entry.json of version 'v1' records no SHA-256 for 'ltr_model.joblib' (artifacts.model.sha256)",
        ),
        (
            '{"artifacts": {"model": {"sha256": null}}}',
            "registry_entry.json of version 'v1' records no SHA-256 for 'ltr_model.joblib' (artifacts.model.sha256)",
        ),
    ],
    ids=["not JSON", "not an object", "no model entry", "sha256 null"],
)
def test_an_entry_without_a_usable_model_hash_is_not_served(tmp_path: Path, text: str, message: str) -> None:
    artifacts = make_artifacts(tmp_path)
    _write_entry(artifacts, "v1", text)
    with pytest.raises(ArtifactResolutionError) as caught:
        resolve_active_artifact(artifacts)
    assert str(caught.value) == message


@pytest.mark.parametrize(
    "value",
    [SYNTHETIC_SHA256[:63], SYNTHETIC_SHA256 + "0", "g" + SYNTHETIC_SHA256[1:], SYNTHETIC_SHA256.upper(), "", 12345],
    ids=["63 chars", "65 chars", "non-hex", "uppercase", "empty", "int"],
)
def test_a_malformed_recorded_hash_is_not_served(tmp_path: Path, value: Any) -> None:
    artifacts = make_artifacts(tmp_path)
    _write_entry(artifacts, "v1", json.dumps({"artifacts": {"model": {"sha256": value}}}))
    with pytest.raises(ArtifactResolutionError) as caught:
        resolve_active_artifact(artifacts)
    assert str(caught.value) == (
        "registry_entry.json of version 'v1' records a malformed SHA-256 for 'ltr_model.joblib' "
        "(64 lowercase hex characters expected)"
    )


def test_an_engine_only_resolve_with_a_broken_entry_still_serves_the_catalog(tmp_path: Path, isolated: None) -> None:
    artifacts = real_artifacts(tmp_path, versions=("v1",), pointer="v1")
    _write_entry(artifacts, "v1", "{ not json")
    engine = CatalogQueryEngine(artifacts_dir=str(artifacts))
    try:
        assert engine.count_records() > 0  # the catalog needs no pickle, so no hash
        with pytest.raises(ArtifactResolutionError) as caught:
            engine.artifact.expected_sha256("ltr_model.joblib")  # the problem is kept and raised when asked
        assert str(caught.value) == "registry_entry.json of version 'v1' cannot be read as JSON"
    finally:
        engine.close()
    with pytest.raises(ArtifactResolutionError):
        resolve_active_artifact(artifacts)  # the model is required: refused at resolution


def _corrupt(version_dir: Path, how: str) -> None:
    if how == "no registry_entry.json":
        (version_dir / "registry_entry.json").unlink()
    elif how == "no recorded hash":
        entry = json.loads((version_dir / "registry_entry.json").read_text(encoding="utf-8"))
        del entry["artifacts"]["model"]["sha256"]
        (version_dir / "registry_entry.json").write_text(json.dumps(entry), encoding="utf-8")
    else:  # one flipped byte in the model
        data = bytearray((version_dir / "ltr_model.joblib").read_bytes())
        data[len(data) // 2] ^= 1
        (version_dir / "ltr_model.joblib").write_bytes(bytes(data))


@pytest.mark.parametrize(
    "how,error",
    [
        ("no registry_entry.json", "has no registry_entry.json"),
        ("no recorded hash", "records no SHA-256 for 'ltr_model.joblib'"),
        ("flipped byte", "ltr_model.joblib failed its integrity check: expected SHA-256 {recorded}…, got "),
    ],
)
def test_the_app_refuses_to_start_unless_the_model_matches_its_recorded_hash(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    isolated: None,
    how: str,
    error: str,
) -> None:
    from app.integrity import ArtifactIntegrityError

    artifacts = real_artifacts(tmp_path, versions=(COMMITTED_VERSION,), pointer=COMMITTED_VERSION)
    _corrupt(artifacts / COMMITTED_VERSION, how)
    serve(monkeypatch, artifacts)
    with caplog.at_level(logging.ERROR, logger="app.main"):
        with pytest.raises((ArtifactResolutionError, ArtifactIntegrityError)) as caught:
            with TestClient(app):
                pytest.fail("the app started")
    committed_entry = json.loads((COMMITTED / COMMITTED_VERSION / "registry_entry.json").read_text(encoding="utf-8"))
    assert error.format(recorded=committed_entry["artifacts"]["model"]["sha256"][:12]) in str(caught.value)
    assert str(tmp_path) not in str(caught.value) and not ABSOLUTE_PATH.search(str(caught.value))
    assert any(r.levelno >= logging.ERROR and "Refusing to start" in r.getMessage() for r in caplog.records)


def test_the_app_starts_on_the_committed_artifact_and_reports_the_same_model_file(isolated: None) -> None:
    with TestClient(app) as client:
        assert client.get("/ready").status_code == 200
        explainer = client.get("/metrics").json()["subsystems"]["shap_explainer"]
    assert explainer["status"] == "ok"
    assert explainer["model_file"] == "ltr_model.joblib"  # /metrics is not covered by the golden responses
    assert Path(str(SHAPExplainer._instance.model_path)).parent.name == COMMITTED_VERSION  # type: ignore[union-attr]


# ── 13. ARTIFACT_VERSION: no field under any name; refused from the environment and from a .env file ──────────


def test_settings_has_no_artifact_version_field_under_any_name() -> None:
    from app.config import Settings

    assert "ARTIFACT_VERSION" not in Settings.model_fields
    assert not [name for name in Settings.model_fields if name.lower() == "artifact_version"]
    assert not hasattr(app_settings, "ARTIFACT_VERSION") and not hasattr(app_settings, "artifact_version")


def test_the_removed_variable_in_a_dotenv_file_is_refused_not_ignored(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.config import Settings

    monkeypatch.delenv("ARTIFACT_VERSION", raising=False)
    dotenv = tmp_path / ".env"
    dotenv.write_text("ARTIFACT_VERSION=v2\n", encoding="utf-8")  # SYNTHETIC TEST DATA
    monkeypatch.setattr(artifacts_module, "settings", Settings(_env_file=str(dotenv)))  # type: ignore[call-arg]
    artifacts = make_artifacts(tmp_path, versions=("v1", "v2"), pointer="v1")
    with pytest.raises(ArtifactResolutionError) as caught:
        resolve_active_artifact(artifacts)
    assert str(caught.value) == (
        "ARTIFACT_VERSION is no longer supported; the registry pointer (active_version.txt) chooses the version"
    )

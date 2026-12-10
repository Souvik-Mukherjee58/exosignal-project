"""No pickle is loaded before its bytes match a recorded SHA-256 (docs/adr/0010-verify-pickles-before-loading.md).

Fixtures are SYNTHETIC TEST DATA built in tmp_path, except where a test needs the committed ranker: it then works on
a copy, with the hash the committed registry_entry.json records. Expected hashes are computed here with hashlib, an
oracle independent of the code under test.
"""

import ast
import hashlib
import importlib.util
import json
import re
import shutil
from pathlib import Path
from typing import Any, Callable, Dict, List

import joblib
import numpy as np
import pandas as pd
import pytest

from app import integrity
from app.artifacts import ArtifactResolutionError, resolve_active_artifact
from app.integrity import ArtifactIntegrityError, load_verified, sha256_file
from app.ml.anomaly_detection import AnomalyDetector
from app.ml.ltr_model import PriorityRanker
from app.ml.model_registry import ModelRegistry
from app.ml.registry_reads import POINTER_FILE

BACKEND = Path(__file__).resolve().parent.parent
REPO = BACKEND.parent
COMMITTED = BACKEND / "artifacts"
COMMITTED_VERSION = (COMMITTED / POINTER_FILE).read_text(encoding="utf-8").strip()
SYNTHETIC_OBJECT = {"note": "SYNTHETIC TEST DATA", "values": [1, 2, 3]}
ABSOLUTE_PATH = re.compile(r"[A-Za-z]:[\\/]|/(?:app|home|tmp|Users|var|private)/")


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _dump(path: Path, obj: Any) -> str:
    joblib.dump(obj, str(path))
    return _sha(path.read_bytes())


def _flip_one_byte(path: Path) -> None:
    data = bytearray(path.read_bytes())
    data[len(data) // 2] ^= 1
    path.write_bytes(bytes(data))


def _no_path_in(message: str, tmp_path: Path) -> None:
    assert str(tmp_path) not in message and not ABSOLUTE_PATH.search(message), message


@pytest.fixture
def joblib_loads(monkeypatch: pytest.MonkeyPatch) -> List[Any]:
    """Every call of joblib.load from now on (the calls still go through)."""
    calls: List[Any] = []
    original = joblib.load

    def spy(*args: Any, **kwargs: Any) -> Any:
        calls.append(args)
        return original(*args, **kwargs)

    monkeypatch.setattr(joblib, "load", spy)
    return calls


@pytest.fixture
def reads(monkeypatch: pytest.MonkeyPatch) -> List[Path]:
    """Every file read by app.integrity from now on (the reads still go through)."""
    calls: List[Path] = []
    original = integrity._read_bytes

    def spy(path: Path) -> bytes:
        calls.append(path)
        return original(path)

    monkeypatch.setattr(integrity, "_read_bytes", spy)
    return calls


@pytest.fixture
def committed_ranker(tmp_path: Path) -> Dict[str, Any]:
    """A copy of the committed ranker, and the SHA-256 its committed registry_entry.json records."""
    artifact = resolve_active_artifact(COMMITTED)
    copy = tmp_path / "ltr_model.joblib"
    shutil.copy(artifact.file("ltr_model.joblib"), copy)
    return {"path": copy, "sha256": artifact.expected_sha256("ltr_model.joblib")}


# ── 1. a correct hash loads ────────────────────────────────────────────────────────────────────────────────────


def test_a_correct_hash_loads_the_object(tmp_path: Path) -> None:
    path = tmp_path / "synthetic.joblib"
    expected = _dump(path, SYNTHETIC_OBJECT)
    assert load_verified(path, expected) == SYNTHETIC_OBJECT


def test_the_committed_ranker_loads_with_its_recorded_hash(committed_ranker: Dict[str, Any]) -> None:
    ranker = PriorityRanker.load(committed_ranker["path"], expected_sha256=committed_ranker["sha256"])
    assert ranker.is_fitted


def test_the_shared_hash_is_64_lowercase_hex_characters_of_the_file(tmp_path: Path) -> None:
    path = tmp_path / "synthetic.bin"
    path.write_bytes(b"SYNTHETIC TEST DATA" * 10_000)  # larger than one read chunk
    assert sha256_file(path) == _sha(path.read_bytes())


# ── 2. one byte flipped: refused, and nothing is unpickled ─────────────────────────────────────────────────────


def test_one_flipped_byte_is_refused_before_anything_is_unpickled(tmp_path: Path, joblib_loads: List[Any]) -> None:
    path = tmp_path / "synthetic.joblib"
    expected = _dump(path, SYNTHETIC_OBJECT)
    _flip_one_byte(path)
    actual = _sha(path.read_bytes())
    with pytest.raises(ArtifactIntegrityError) as caught:
        load_verified(path, expected)
    assert str(caught.value) == (
        f"synthetic.joblib failed its integrity check: expected SHA-256 {expected[:12]}…, got {actual[:12]}…"
    )
    assert joblib_loads == []
    _no_path_in(str(caught.value), tmp_path)


def test_a_flipped_byte_in_the_ranker_is_refused_before_anything_is_unpickled(
    committed_ranker: Dict[str, Any], joblib_loads: List[Any], tmp_path: Path
) -> None:
    _flip_one_byte(committed_ranker["path"])
    with pytest.raises(ArtifactIntegrityError, match="ltr_model.joblib failed its integrity check"):
        PriorityRanker.load(committed_ranker["path"], expected_sha256=committed_ranker["sha256"])
    assert joblib_loads == []


def test_the_hashes_are_compared_in_constant_time(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A plain == gives the same answers; only hmac.compare_digest does not leak where the hashes differ."""
    path = tmp_path / "synthetic.joblib"
    expected = _dump(path, SYNTHETIC_OBJECT)
    calls: List[Any] = []
    original = integrity.hmac.compare_digest

    def spy(a: Any, b: Any) -> bool:
        calls.append((a, b))
        return original(a, b)

    monkeypatch.setattr(integrity.hmac, "compare_digest", spy)
    load_verified(path, expected)
    _flip_one_byte(path)
    with pytest.raises(ArtifactIntegrityError):
        load_verified(path, expected)
    assert calls == [(expected, expected), (_sha(path.read_bytes()), expected)]


# ── 3. a path without a hash is refused before any read ────────────────────────────────────────────────────────


def test_a_ranker_path_without_a_hash_is_refused_before_any_read(
    committed_ranker: Dict[str, Any], reads: List[Path], joblib_loads: List[Any]
) -> None:
    with pytest.raises(ValueError) as caught:
        PriorityRanker.load(committed_ranker["path"])  # type: ignore[call-overload]
    assert str(caught.value) == "PriorityRanker.load needs expected_sha256 when a path is given"
    assert reads == [] and joblib_loads == []


# ── 4. a malformed hash is an error ────────────────────────────────────────────────────────────────────────────

MALFORMED: List[Callable[[str], Any]] = [
    lambda good: good[:63],  # too short
    lambda good: good + "0",  # too long
    lambda good: "g" + good[1:],  # not hex
    lambda good: good.upper(),  # the writer (hexdigest) produces lowercase only
    lambda good: "",
    lambda good: int(good, 16),  # not a string
]


@pytest.mark.parametrize("make", MALFORMED, ids=["63 chars", "65 chars", "non-hex", "uppercase", "empty", "int"])
def test_a_malformed_expected_hash_is_refused_before_any_read(
    tmp_path: Path, make: Callable[[str], Any], reads: List[Path], joblib_loads: List[Any]
) -> None:
    path = tmp_path / "synthetic.joblib"
    good = _dump(path, SYNTHETIC_OBJECT)
    with pytest.raises(ArtifactIntegrityError) as caught:
        load_verified(path, make(good))
    assert str(caught.value) == (
        "the expected SHA-256 of 'synthetic.joblib' is malformed (64 lowercase hex characters expected)"
    )
    assert reads == [] and joblib_loads == []


# ── 5. the bytes that were hashed are the bytes that load ──────────────────────────────────────────────────────


def test_a_file_replaced_after_hashing_does_not_change_what_loads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "synthetic.joblib"
    expected = _dump(path, SYNTHETIC_OBJECT)
    other = tmp_path / "other.joblib"
    _dump(other, {"note": "SYNTHETIC TEST DATA", "swapped": True})
    original = integrity._read_bytes

    def read_then_swap(p: Path) -> bytes:
        data = original(p)
        shutil.copy(other, p)  # the file on disk changes right after it was read and before anything loads
        return data

    monkeypatch.setattr(integrity, "_read_bytes", read_then_swap)
    assert load_verified(path, expected) == SYNTHETIC_OBJECT
    assert _sha(path.read_bytes()) != expected  # the swap did happen


# ── 7. a promoted version gets hashes the resolver accepts; one without hashes cannot be served ────────────────


def _version(artifacts: Path, version: str) -> Path:
    (artifacts / version).mkdir(parents=True)
    _dump(artifacts / version / "ltr_model.joblib", {"note": "SYNTHETIC TEST DATA", "version": version})
    (artifacts / version / "planets.parquet").write_bytes(b"SYNTHETIC TEST DATA")
    return artifacts / version


def test_a_registered_and_promoted_version_is_accepted_by_the_resolver(tmp_path: Path) -> None:
    artifacts = tmp_path / "artifacts"
    version_dir = _version(artifacts, "v2_synthetic")
    registry = ModelRegistry(artifacts_dir=str(artifacts))
    registry.register_version(
        "v2_synthetic", str(version_dir / "ltr_model.joblib"), str(version_dir / "planets.parquet"), {}, {}
    )
    registry.promote("v2_synthetic")
    artifact = resolve_active_artifact(artifacts)
    assert artifact.version == "v2_synthetic"
    assert artifact.expected_sha256("ltr_model.joblib") == _sha((version_dir / "ltr_model.joblib").read_bytes())
    loaded = load_verified(artifact.file("ltr_model.joblib"), artifact.expected_sha256("ltr_model.joblib"))
    assert loaded == {"note": "SYNTHETIC TEST DATA", "version": "v2_synthetic"}


def test_a_promoted_version_without_hashes_cannot_be_served(tmp_path: Path) -> None:
    artifacts = tmp_path / "artifacts"
    _version(artifacts, "v3_synthetic")
    # The registry now refuses to record such an entry (docs/design/d2-safe-promotion.md, F1/F2), so it is written
    # by hand, as an old or hand-edited deployment could hold it: serving must still refuse it.
    entry = {"version": "v3_synthetic", "artifacts": {"model": {"sha256": None}, "parquet": {"sha256": None}}}
    (artifacts / "v3_synthetic" / "registry_entry.json").write_text(json.dumps(entry), encoding="utf-8")
    (artifacts / "active_version.txt").write_text("v3_synthetic", encoding="utf-8")
    with pytest.raises(ArtifactResolutionError) as caught:
        resolve_active_artifact(artifacts)
    assert str(caught.value) == (
        "registry_entry.json of version 'v3_synthetic' records no SHA-256 for 'ltr_model.joblib' "
        "(artifacts.model.sha256)"
    )


# ── 8. the anomaly model ───────────────────────────────────────────────────────────────────────────────────────


@pytest.fixture
def saved_detector(tmp_path: Path) -> Dict[str, Any]:
    rng = np.random.default_rng(0)
    frame = pd.DataFrame(rng.normal(size=(40, 3)), columns=["planet_radius", "planet_mass", "orbital_period"])
    detector = AnomalyDetector(contamination=0.1, random_state=0)  # SYNTHETIC TEST DATA
    detector.fit(frame)
    path = tmp_path / "model.joblib"
    detector.save_model(str(path))
    return {"path": path, "sha256": _sha(path.read_bytes()), "frame": frame, "detector": detector}


def test_the_anomaly_model_loads_with_a_correct_hash(saved_detector: Dict[str, Any]) -> None:
    loaded = AnomalyDetector()
    loaded.load_model(str(saved_detector["path"]), expected_sha256=saved_detector["sha256"])
    frame = saved_detector["frame"]
    original = saved_detector["detector"].isolation_forest.decision_function(
        saved_detector["detector"].scaler.transform(frame)
    )
    again = loaded.isolation_forest.decision_function(loaded.scaler.transform(frame))
    np.testing.assert_allclose(again, original, rtol=0.0, atol=1e-12)


def test_a_flipped_byte_in_the_anomaly_model_is_refused_before_anything_is_unpickled(
    saved_detector: Dict[str, Any], joblib_loads: List[Any]
) -> None:
    _flip_one_byte(saved_detector["path"])
    with pytest.raises(ArtifactIntegrityError, match="model.joblib failed its integrity check"):
        AnomalyDetector().load_model(str(saved_detector["path"]), expected_sha256=saved_detector["sha256"])
    assert joblib_loads == []


def test_the_anomaly_model_needs_a_hash(
    saved_detector: Dict[str, Any], reads: List[Path], joblib_loads: List[Any]
) -> None:
    with pytest.raises(TypeError):
        AnomalyDetector().load_model(str(saved_detector["path"]))  # type: ignore[call-arg]
    with pytest.raises(ValueError) as caught:
        AnomalyDetector().load_model(str(saved_detector["path"]), expected_sha256=None)  # type: ignore[arg-type]
    assert str(caught.value) == "AnomalyDetector.load_model needs expected_sha256 when a path is given"
    assert reads == [] and joblib_loads == []


# ── 10. scripts/reproduce_artifact.py uses the shared hashing function ─────────────────────────────────────────

SCRIPT = REPO / "scripts" / "reproduce_artifact.py"


def test_the_reproduction_script_defines_no_hashing_of_its_own() -> None:
    tree = ast.parse(SCRIPT.read_text(encoding="utf-8"))
    imported = {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
    imported |= {node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
    assert "hashlib" not in imported
    assert not [n for n in ast.walk(tree) if isinstance(n, ast.Name) and n.id == "hashlib"]


def test_the_reproduction_script_hashes_with_the_shared_function() -> None:
    spec = importlib.util.spec_from_file_location("reproduce_artifact_under_test", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.sha256 is sha256_file


# ── recorded hashes are read by key, never from the recorded "path" ────────────────────────────────────────────


def test_the_recorded_path_is_never_used(tmp_path: Path) -> None:
    artifacts = tmp_path / "artifacts"
    version_dir = _version(artifacts, "v4_synthetic")
    entry = {
        "version": "v4_synthetic",
        "artifacts": {
            "model": {
                "path": "C:\\elsewhere\\other.joblib",
                "sha256": _sha((version_dir / "ltr_model.joblib").read_bytes()),
            },
            "parquet": {"path": "/elsewhere/other.parquet"},
        },
    }
    (version_dir / "registry_entry.json").write_text(json.dumps(entry), encoding="utf-8")
    (artifacts / POINTER_FILE).write_text("v4_synthetic", encoding="utf-8")
    artifact = resolve_active_artifact(artifacts)
    assert (
        load_verified(artifact.file("ltr_model.joblib"), artifact.expected_sha256("ltr_model.joblib"))["version"]
        == "v4_synthetic"
    )

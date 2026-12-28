"""Publishing a finished build in one step (app/pipeline_publish.py, docs/design/d5-pipeline-crash-safety.md)."""

import json
from pathlib import Path

import pytest

from app.pipeline_publish import (
    BUILD_DIR,
    BuildInProgress,
    VersionExists,
    atomic_path,
    content_hashes,
    publish,
    staging_directory,
)


def _fill(directory: Path, content: str, built_at: str = "now") -> None:
    (directory / "planets.parquet").write_text(content, encoding="utf-8")
    manifest = {"build_timestamp": built_at, "files": content_hashes(directory)}
    (directory / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")


def _publish(artifacts: Path, content: str, built_at: str = "now") -> bool:
    with staging_directory(artifacts, "v1") as staging:
        _fill(staging, content, built_at)
        return publish(staging, artifacts / "v1")


def test_a_build_appears_under_its_version_and_leaves_no_working_directory(tmp_path: Path) -> None:
    assert _publish(tmp_path, "a") is True
    assert (tmp_path / "v1" / "planets.parquet").read_text(encoding="utf-8") == "a"
    assert [p for p in (tmp_path / BUILD_DIR).iterdir() if p.is_dir()] == []


def test_the_same_content_keeps_the_first_build_and_its_record(tmp_path: Path) -> None:
    _publish(tmp_path, "a", built_at="first")
    assert _publish(tmp_path, "a", built_at="second") is False
    assert json.loads((tmp_path / "v1" / "manifest.json").read_text(encoding="utf-8"))["build_timestamp"] == "first"


def test_other_content_is_refused_and_changes_nothing(tmp_path: Path) -> None:
    _publish(tmp_path, "a")
    with pytest.raises(VersionExists, match="already exists with other content"):
        _publish(tmp_path, "b")
    assert (tmp_path / "v1" / "planets.parquet").read_text(encoding="utf-8") == "a"


def test_a_second_build_at_the_same_time_is_refused_and_does_not_disturb_the_first(tmp_path: Path) -> None:
    with staging_directory(tmp_path, "v1") as staging:
        _fill(staging, "a")
        with pytest.raises(BuildInProgress), staging_directory(tmp_path, "v2"):
            pass
        assert publish(staging, tmp_path / "v1") is True


def test_what_a_killed_build_left_behind_is_removed_by_the_next(tmp_path: Path) -> None:
    left = tmp_path / BUILD_DIR / "v0-abc"
    left.mkdir(parents=True)
    (left / "half").write_text("x", encoding="utf-8")
    with staging_directory(tmp_path, "v1"):
        assert not left.exists()


def test_a_failed_copy_keeps_the_old_file_and_no_temporary_one(tmp_path: Path) -> None:
    target = tmp_path / "report.json"
    target.write_text("old", encoding="utf-8")
    with pytest.raises(RuntimeError), atomic_path(target) as tmp:
        tmp.write_text("hal", encoding="utf-8")
        raise RuntimeError
    assert target.read_text(encoding="utf-8") == "old"
    assert list(tmp_path.iterdir()) == [target]

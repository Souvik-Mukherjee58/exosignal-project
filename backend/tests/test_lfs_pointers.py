"""A Git LFS pointer in place of the data stops with "run git lfs pull", not with a parse or hash error.

Pointer files are written in tmp_path; the committed artifacts are only copied.
"""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from app.artifacts import ArtifactResolutionError, resolve_active_artifact
from app.integrity import is_lfs_pointer

BACKEND = Path(__file__).resolve().parent.parent
VERSION = (BACKEND / "artifacts" / "active_version.txt").read_text(encoding="utf-8").strip()
POINTER = b"version https://git-lfs.github.com/spec/v1\noid sha256:" + b"0" * 64 + b"\nsize 2252404\n"


@pytest.fixture
def clone(tmp_path: Path) -> Path:
    """A backend directory as a clone without `git lfs pull` has it."""
    shutil.copytree(BACKEND / "artifacts" / VERSION, tmp_path / "artifacts" / VERSION)
    (tmp_path / "artifacts" / "active_version.txt").write_text(VERSION, encoding="utf-8")
    (tmp_path / "artifacts" / VERSION / "planets.parquet").write_bytes(POINTER)
    return tmp_path


def test_a_pointer_is_recognised_and_data_is_not(tmp_path: Path) -> None:
    (tmp_path / "pointer").write_bytes(POINTER)
    (tmp_path / "empty").write_bytes(b"")
    assert is_lfs_pointer(tmp_path / "pointer")
    assert not is_lfs_pointer(tmp_path / "empty")
    assert not is_lfs_pointer(BACKEND / "artifacts" / VERSION / "planets.parquet")


def test_the_app_refuses_a_pointer_and_names_the_command(clone: Path) -> None:
    with pytest.raises(ArtifactResolutionError, match=r"'planets\.parquet'.*git lfs pull"):
        resolve_active_artifact(clone / "artifacts")


def test_a_test_run_stops_at_once_and_names_the_command(clone: Path) -> None:
    """The real conftest in a fresh pytest, in a clone whose catalog is a pointer."""
    (clone / "tests" / "fixtures").mkdir(parents=True)
    shutil.copy(BACKEND / "tests" / "conftest.py", clone / "tests" / "conftest.py")
    (clone / "tests" / "test_anything.py").write_text("def test_anything():\n    pass\n", encoding="utf-8")
    env = {**os.environ, "PYTHONPATH": str(BACKEND)}
    done = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests"],
        cwd=clone,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    output = done.stdout + done.stderr
    assert done.returncode != 0, output
    assert "git lfs pull" in output and "planets.parquet" in output
    assert "Traceback" not in output and "passed" not in output

"""Building a version aside and publishing it in one step (docs/design/d5-pipeline-crash-safety.md).

A build writes into <artifacts>/.build/<version>-<random>/ and never into a version directory. When every file is
written and synced, one rename makes it <artifacts>/<version>/. A build that dies at any point leaves the published
versions as they were; the next build removes what it left behind.
"""

import contextlib
import json
import os
import shutil
import tempfile
from pathlib import Path
from typing import Dict, Iterator

import filelock

from app.integrity import sha256_file
from app.ml.registry_io import _fsync_dir, _replace

BUILD_DIR = ".build"  # not a valid version name (VERSION_PATTERN), so no reader takes it for a version
MANIFEST = "manifest.json"
# Records of when and where a version was built; they differ between two builds of the same content.
RECORD_FILES = frozenset({MANIFEST, "registry_entry.json"})


class BuildInProgress(RuntimeError):
    """Another build is running in the same artifacts directory."""


class VersionExists(RuntimeError):
    """The version is already published with other content. A published version never changes."""


@contextlib.contextmanager
def staging_directory(artifacts_dir: Path, version: str) -> Iterator[Path]:
    """A private directory to build in; one build at a time. Removed at the end unless publish() renamed it."""
    build_root = artifacts_dir / BUILD_DIR
    build_root.mkdir(parents=True, exist_ok=True)
    (build_root / ".gitignore").write_text("*\n", encoding="utf-8")  # the repository's own artifacts/ stays clean
    lock = filelock.FileLock(str(build_root / "lock"))
    try:
        lock.acquire(timeout=0)
    except filelock.Timeout as error:
        raise BuildInProgress(f"another build is running in {artifacts_dir}") from error
    try:
        for left_behind in build_root.iterdir():  # by a killed build: this process holds the lock, so none is running
            if left_behind.is_dir():
                shutil.rmtree(left_behind)
        staging = Path(tempfile.mkdtemp(dir=build_root, prefix=f"{version}-"))
        os.chmod(staging, 0o755)  # mkdtemp makes it private; the served version must be readable
        try:
            yield staging
        finally:
            shutil.rmtree(staging, ignore_errors=True)
    finally:
        lock.release()


def content_hashes(version_dir: Path) -> Dict[str, str]:
    """The SHA-256 of every file of a version except its records: what "the same artifact" means."""
    return {
        path.name: sha256_file(path)
        for path in sorted(version_dir.iterdir())
        if path.is_file() and path.name not in RECORD_FILES
    }


def _sync_file(path: Path) -> None:
    with open(path, "r+b") as f:
        os.fsync(f.fileno())


def publish(staging: Path, version_dir: Path) -> bool:
    """Make the finished build the version directory; True if it is new, False if the same content was there already.

    Raises VersionExists, changing nothing, when the version exists with other content.
    """
    if version_dir.exists() and any(version_dir.iterdir()):
        built = json.loads((staging / MANIFEST).read_text(encoding="utf-8"))["files"]
        if content_hashes(version_dir) == built and (version_dir / MANIFEST).is_file():
            return False
        raise VersionExists(
            f"version {version_dir.name!r} already exists with other content; a version never changes: "
            "build with another --version"
        )
    for path in staging.iterdir():
        _sync_file(path)
    _fsync_dir(staging)
    if version_dir.exists():
        version_dir.rmdir()  # empty; Windows cannot rename onto a directory
    _replace(staging, version_dir)
    _fsync_dir(version_dir.parent)
    return True


@contextlib.contextmanager
def atomic_path(path: Path) -> Iterator[Path]:
    """A temporary path beside `path` to write to; it replaces `path` when the block ends without an error."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        yield tmp
        _sync_file(tmp)
        _replace(tmp, path)
        _fsync_dir(path.parent)
    finally:
        tmp.unlink(missing_ok=True)

"""The one place that decides which artifact version the app serves.

The version is the one named by the registry's pointer file (active_version.txt, written by model_registry), or the
app refuses to start. There is no search for "any version directory", no legacy catalog and no environment
override: serving a different version from the one the registry names, silently, is the bug this module prevents.
"""

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, Mapping, Tuple

from app.config import settings
from app.integrity import is_lfs_pointer, parse_sha256, verify_file
from app.ml.registry_reads import ENTRY_FILE, POINTER_FILE, VERSION_PATTERN

# Everything the served app needs from a version directory. The engine alone needs only the catalog.
REQUIRED_FILES = ("planets.parquet", "ltr_model.joblib")

# Every pickle the served app loads, and the registry_entry.json key that records its SHA-256 (docs/adr/0010).
# The hash is found by this key and the file name, never from the recorded "path" (written on another machine).
PICKLE_ENTRY_KEYS = {"ltr_model.joblib": "model"}

REMOVED_VARIABLE = "ARTIFACT_VERSION"


class ArtifactResolutionError(Exception):
    """The active artifact version cannot be determined or is incomplete.

    Messages name the version or the file only, never a filesystem path: they can reach an HTTP response.
    """


@dataclass(frozen=True)
class ActiveArtifact:
    """The version chosen once, and its directory. Later asks are answered from this directory, never from the pointer.

    It also carries the SHA-256 that registry_entry.json records for each pickle, read once at resolution; for a
    pickle that was not required then, the reason it has none is kept and raised when the hash is asked for.
    """

    version: str
    version_dir: Path
    pickle_sha256: Mapping[str, str] = field(default_factory=dict, hash=False)
    pickle_problems: Mapping[str, str] = field(default_factory=dict, hash=False)

    def file(self, name: str) -> Path:
        """A file of this version; ArtifactResolutionError when it is missing or only a Git LFS pointer to the data."""
        path = self.version_dir / name
        if not path.is_file():
            raise ArtifactResolutionError(f"version {self.version!r} lacks the required file {name!r}")
        if is_lfs_pointer(path):
            raise ArtifactResolutionError(
                f"{name!r} of version {self.version!r} is a Git LFS pointer, not the data: run 'git lfs pull'"
            )
        return path

    def expected_sha256(self, name: str) -> str:
        """The recorded SHA-256 of a pickle of this version; ArtifactResolutionError when there is none."""
        if name in self.pickle_sha256:
            return self.pickle_sha256[name]
        raise ArtifactResolutionError(
            self.pickle_problems.get(name, f"version {self.version!r} records no SHA-256 for {name!r}")
        )


def _refuse_removed_variable() -> None:
    # An operator who still sets it believes the version is pinned; ignoring it silently would be the same bug.
    # Settings has no such field: it records whether a .env file set it (config.Settings.removed_variables).
    if os.environ.get(REMOVED_VARIABLE, "").strip() or REMOVED_VARIABLE in settings.removed_variables():
        raise ArtifactResolutionError(
            f"{REMOVED_VARIABLE} is no longer supported; the registry pointer ({POINTER_FILE}) chooses the version"
        )


def _recorded_pickle_hashes(version: str, version_dir: Path) -> Tuple[Dict[str, str], Dict[str, str]]:
    """The SHA-256 recorded for each pickle in registry_entry.json, and, for each without one, why."""
    hashes: Dict[str, str] = {}
    problems: Dict[str, str] = {}
    try:
        entry: Any = json.loads((version_dir / ENTRY_FILE).read_text(encoding="utf-8"))
    except FileNotFoundError:
        for name in PICKLE_ENTRY_KEYS:
            problems[name] = f"version {version!r} has no {ENTRY_FILE}, so the SHA-256 of {name!r} is unknown"
        return hashes, problems
    except (OSError, ValueError):  # unreadable, not UTF-8 (UnicodeDecodeError is a ValueError) or not JSON
        for name in PICKLE_ENTRY_KEYS:
            problems[name] = f"{ENTRY_FILE} of version {version!r} cannot be read as JSON"
        return hashes, problems
    for name, key in PICKLE_ENTRY_KEYS.items():
        artifacts = entry.get("artifacts") if isinstance(entry, dict) else None
        record = artifacts.get(key) if isinstance(artifacts, dict) else None
        value = record.get("sha256") if isinstance(record, dict) else None
        if value is None:
            problems[name] = (
                f"{ENTRY_FILE} of version {version!r} records no SHA-256 for {name!r} (artifacts.{key}.sha256)"
            )
        elif parse_sha256(value) is None:
            problems[name] = (
                f"{ENTRY_FILE} of version {version!r} records a malformed SHA-256 for {name!r} "
                "(64 lowercase hex characters expected)"
            )
        else:
            hashes[name] = value
    return hashes, problems


def _read_pointer(artifacts_dir: Path) -> str:
    pointer = artifacts_dir / POINTER_FILE
    try:
        text = pointer.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise ArtifactResolutionError(f"the pointer file {POINTER_FILE} is missing") from None
    except (OSError, UnicodeDecodeError):
        raise ArtifactResolutionError(f"the pointer file {POINTER_FILE} cannot be read as text") from None
    version = text.strip()  # the registry writes no newline; every reader strips, so a trailing one is accepted
    if not version:
        raise ArtifactResolutionError(f"the pointer file {POINTER_FILE} is empty")
    return version


def _real(path: Path) -> Path:
    """The path with every link followed. A seam: tests make a path resolve elsewhere without needing a symlink."""
    return path.resolve()


def _ensure_inside(base: Path, candidate: Path, what: str) -> None:
    """Raise unless `candidate` is a direct child of `base`. Pure: the paths are compared lexically, as given.

    Callers pass resolved paths, so a link that leads out of `base` shows up as a candidate that is not its child.
    """
    if Path(os.path.normpath(candidate)).parent != Path(os.path.normpath(base)):
        raise ArtifactResolutionError(f"{what} resolves outside the artifacts directory")


def _version_directory(artifacts_dir: Path, version: str) -> Path:
    if not VERSION_PATTERN.fullmatch(version):
        raise ArtifactResolutionError(f"the pointer names {version!r}, which is not a valid version name")
    version_dir = _real(artifacts_dir / version)
    _ensure_inside(_real(artifacts_dir), version_dir, f"version {version!r}")
    if not version_dir.is_dir():
        raise ArtifactResolutionError(f"the pointer names version {version!r}, whose directory does not exist")
    return version_dir


def resolve_active_artifact(artifacts_dir: Path, require: Iterable[str] = REQUIRED_FILES) -> ActiveArtifact:
    """The version named by the pointer in `artifacts_dir`, checked to hold every file in `require`.

    A required pickle must also have a well-formed SHA-256 in the version's registry_entry.json.
    """
    _refuse_removed_variable()
    artifacts_dir = Path(artifacts_dir)
    return resolve_artifact_version(artifacts_dir, _read_pointer(artifacts_dir), require)


def resolve_artifact_version(
    artifacts_dir: Path, version: str, require: Iterable[str] = REQUIRED_FILES
) -> ActiveArtifact:
    """The version `version` in `artifacts_dir`, with the same checks as the pointer's version gets at startup.

    Promotion runs it on a candidate before switching the pointer (docs/design/d2-safe-promotion.md, F2).
    """
    artifacts_dir = Path(artifacts_dir)
    version_dir = _version_directory(artifacts_dir, version)
    hashes, problems = _recorded_pickle_hashes(version, version_dir)
    artifact = ActiveArtifact(version=version, version_dir=version_dir, pickle_sha256=hashes, pickle_problems=problems)
    required = tuple(require)
    for name in required:
        artifact.file(name)
    for name in required:
        if name in PICKLE_ENTRY_KEYS:
            artifact.expected_sha256(name)  # raises when the hash is missing or malformed
    return artifact


def verify_required_pickles(artifact: ActiveArtifact, require: Iterable[str] = REQUIRED_FILES) -> None:
    """Hash every required pickle and compare it with its recorded SHA-256 (startup); ArtifactIntegrityError if not."""
    for name in require:
        if name in PICKLE_ENTRY_KEYS:
            verify_file(artifact.file(name), artifact.expected_sha256(name))

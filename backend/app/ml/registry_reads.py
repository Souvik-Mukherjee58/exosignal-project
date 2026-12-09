"""Lock-free reads of the model registry: committed entries, statuses, integrity and metric comparison.

Each read operation reads the pointer once and registry.json once; every status it returns is derived from the
pointer it read. Separate calls are not one snapshot. Mutations live in app.ml.model_registry.
"""

import copy
import datetime
import json
import logging
import re
from pathlib import Path, PureWindowsPath
from typing import Any, Dict, List, NamedTuple, Optional, Tuple, cast

from app.config import resolve_artifacts_dir
from app.integrity import sha256_file
from app.ml.registry_io import _read_text

logger = logging.getLogger(__name__)

REGISTRY_FILE = "registry.json"
POINTER_FILE = "active_version.txt"
ENTRY_FILE = "registry_entry.json"
LOCK_FILE = "registry.lock"
DEFAULT_LOCK_TIMEOUT = 30.0
VERSION_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


class _Snapshot(NamedTuple):
    pointer: Optional[str]
    registry: Dict[str, Any]


def _derived_status(version: str, pointer: Optional[str], stored: Optional[str]) -> str:
    """The pointer decides which version is in production; the stored status only fills in the rest."""
    if pointer is None:
        return stored or "registered"
    if version == pointer:
        return "production"
    if stored == "production":
        return "archived"
    return stored or "registered"


def _valid_entry(entry: Any, version: str) -> bool:
    if not isinstance(entry, dict) or entry.get("version") != version:
        return False
    artifacts = entry.get("artifacts")
    return (
        isinstance(artifacts, dict)
        and isinstance(artifacts.get("model"), dict)
        and isinstance(artifacts.get("parquet"), dict)
    )


class RegistryReader:
    """The read side of ModelRegistry: never takes the lock, never writes."""

    def __init__(self, artifacts_dir: Optional[str] = None, lock_timeout: float = DEFAULT_LOCK_TIMEOUT):
        self.artifacts_dir = resolve_artifacts_dir(artifacts_dir)
        self.registry_path = self.artifacts_dir / REGISTRY_FILE
        self.pointer_path = self.artifacts_dir / POINTER_FILE
        self.lock_timeout = lock_timeout
        # The index as last read or written by this instance (kept for callers that inspect it).
        # Every operation reloads it from disk: an instance never answers from a stale copy.
        self._registry = self._load_registry()

    # ── storage ────────────────────────────────────────────────────────────────────────────────────────

    def _load_registry(self) -> Dict[str, Any]:
        """Load the index from disk, or a new empty one."""
        try:
            return cast(Dict[str, Any], json.loads(_read_text(self.registry_path)))
        except FileNotFoundError:
            pass
        return {
            "schema_version": "1.0",
            "created_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "versions": {},
            "promotion_history": [],
        }

    def _read_pointer(self) -> Optional[str]:
        try:
            return _read_text(self.pointer_path).strip()
        except FileNotFoundError:
            return None

    def _snapshot(self) -> _Snapshot:
        """One read of the pointer, then one read of the index. Statuses are derived from this pointer."""
        pointer = self._read_pointer()
        registry = self._load_registry()
        self._registry = registry
        return _Snapshot(pointer, registry)

    @staticmethod
    def _compute_checksum(filepath: Path) -> str:
        """Compute SHA256 checksum of a file (the shared app.integrity.sha256_file)."""
        return sha256_file(filepath)

    # ── committed entries (visibility) ─────────────────────────────────────────────────────────────────

    def _committed_entry(self, version: str) -> Optional[Dict[str, Any]]:
        """The committed artifacts/<version>/registry_entry.json, or None.

        A version exists only if this file exists, parses and is valid. The file is written atomically, so a
        version is either fully registered or absent; an index entry alone never makes a version visible.
        """
        if not VERSION_PATTERN.fullmatch(version):
            return None
        path = self.artifacts_dir / version / ENTRY_FILE
        try:
            text = _read_text(path)
        except FileNotFoundError:
            return None
        except PermissionError:  # still refused after the Windows retries: an error, not an absent version
            raise
        except OSError:
            logger.warning("Registry entry of %s is unreadable; the version is not visible", version, exc_info=True)
            return None
        try:
            entry = json.loads(text)
        except json.JSONDecodeError:
            logger.warning("Registry entry of %s is not valid JSON; the version is not visible", version)
            return None
        if not _valid_entry(entry, version):
            logger.warning("Registry entry of %s is incomplete or names another version; not visible", version)
            return None
        return cast(Dict[str, Any], entry)

    def _view(self, version: str, snap: _Snapshot) -> Optional[Dict[str, Any]]:
        committed = self._committed_entry(version)
        if committed is None:
            return None
        indexed = snap.registry.get("versions", {}).get(version) or {}
        # A local index can be older than the committed record: only the deployment status is taken from it.
        stored = indexed.get("status", committed.get("status"))
        return {**committed, "status": _derived_status(version, snap.pointer, stored)}

    def _visible_candidates(self) -> List[str]:
        return sorted(p.parent.name for p in self.artifacts_dir.glob(f"*/{ENTRY_FILE}"))

    def _all_entries(self, snap: Optional[_Snapshot] = None) -> Dict[str, Dict[str, Any]]:
        """Every visible version, with statuses derived from ONE pointer read."""
        snap = snap or self._snapshot()
        entries: Dict[str, Dict[str, Any]] = {}
        for tag in self._visible_candidates():
            entry = self._view(tag, snap)
            if entry is not None:
                entries[tag] = entry
        return entries

    def _artifact_file(self, version: str, recorded_path: str) -> Path:
        """The artifact of THIS version directory.

        The recorded path can come from another machine (Windows separators, another working directory),
        so only its file name is used.
        """
        return self.artifacts_dir / version / PureWindowsPath(recorded_path).name

    # ── reads (no lock; see the module docstring for what each guarantees) ─────────────────────────────

    def get_version(self, version: str) -> Optional[Dict[str, Any]]:
        """Metadata of a visible version (a valid committed registry_entry.json), or None.

        The status is derived from the pointer read during this call.
        """
        return self._view(version, self._snapshot())

    def get_active_version(self) -> Optional[str]:
        """Get the currently active (production) version tag: active_version.txt, read once."""
        return self._read_pointer()

    def get_active_entry(self) -> Tuple[Optional[str], Optional[Dict[str, Any]]]:
        """The active version and its entry, from ONE snapshot (they cannot disagree)."""
        snap = self._snapshot()
        if snap.pointer is None:
            return None, None
        return snap.pointer, self._view(snap.pointer, snap)

    def list_versions(self) -> List[Dict[str, Any]]:
        """List all registered versions with summary metadata (statuses from one pointer read)."""
        return self.list_versions_with_active()[1]

    def list_versions_with_active(self) -> Tuple[Optional[str], List[Dict[str, Any]]]:
        """The active version and every visible version, from ONE snapshot."""
        snap = self._snapshot()
        versions = []
        for tag, entry in sorted(
            self._all_entries(snap).items(), key=lambda x: x[1].get("registered_at", ""), reverse=True
        ):
            versions.append(
                {
                    "version": tag,
                    "status": entry.get("status", "unknown"),
                    "registered_at": entry.get("registered_at"),
                    "ndcg_at_10": entry.get("evaluation", {}).get("ndcg@10"),
                    "map": entry.get("evaluation", {}).get("map"),
                    "precision_at_10": entry.get("evaluation", {}).get("precision@10"),
                    "notes": entry.get("notes", ""),
                }
            )
        return snap.pointer, versions

    def promotion_history(self) -> List[Dict[str, Any]]:
        """Completed promotions (an interrupted one appears after recovery)."""
        return copy.deepcopy(self._snapshot().registry.get("promotion_history", []))

    def validate_integrity(self, version: str) -> Dict[str, Any]:
        """
        Validate artifact integrity by recomputing SHA256 checksums
        and comparing against registered values.

        Uses only the version's own directory and committed entry, which promotions never change, so a
        pending or interrupted promotion does not affect the result.
        """
        entry = self.get_version(version)
        if not entry:
            return {"valid": False, "error": f"Version '{version}' not found in registry"}

        results: Dict[str, Any] = {"version": version, "checks": {}}
        all_valid = True

        for artifact_key in ["model", "parquet"]:
            artifact_info = entry.get("artifacts", {}).get(artifact_key, {})
            filepath = self._artifact_file(version, artifact_info.get("path") or "missing")
            expected_sha = artifact_info.get("sha256")

            if not filepath.is_file():
                results["checks"][artifact_key] = {"status": "MISSING", "file": filepath.name}
                all_valid = False
            elif expected_sha:
                actual_sha = self._compute_checksum(filepath)
                matched = actual_sha == expected_sha
                results["checks"][artifact_key] = {
                    "status": "OK" if matched else "CORRUPTED",
                    "expected_sha256": expected_sha[:16] + "...",
                    "actual_sha256": actual_sha[:16] + "...",
                }
                if not matched:
                    all_valid = False
            else:  # nothing to compare with: not evidence of integrity
                results["checks"][artifact_key] = {"status": "NO_CHECKSUM"}
                all_valid = False

        results["valid"] = all_valid
        return results

    def compare_versions(self, version_a: str, version_b: str) -> Dict[str, Any]:
        """
        Compare evaluation metrics between two registered versions.
        Useful for promotion decisions and A/B analysis.
        """
        entry_a = self.get_version(version_a)
        entry_b = self.get_version(version_b)

        if not entry_a or not entry_b:
            missing = version_a if not entry_a else version_b
            return {"error": f"Version '{missing}' not found"}

        eval_a = entry_a.get("evaluation", {})
        eval_b = entry_b.get("evaluation", {})

        metrics = ["ndcg@10", "map", "precision@10", "pr_auc"]
        comparison = {}
        for m in metrics:
            val_a = eval_a.get(m)
            val_b = eval_b.get(m)
            if val_a is not None and val_b is not None:
                comparison[m] = {
                    version_a: round(val_a, 4),
                    version_b: round(val_b, 4),
                    "delta": round(val_a - val_b, 4),
                    "winner": version_a if val_a >= val_b else version_b,
                }

        return {"version_a": version_a, "version_b": version_b, "metric_comparison": comparison}

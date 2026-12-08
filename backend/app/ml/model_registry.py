"""Model Registry for versioned ML artifact lifecycle management.

Tracks model lineage, training provenance, evaluation metrics, and deployment status
across versioned artifact directories, without external infrastructure (MLflow, W&B, etc.).

Registry Structure:
    artifacts/
    ├── active_version.txt         # THE source of truth for the active version (the deployment contract)
    ├── registry.json              # Local index (git-ignored): stored statuses, promotion history, pending intent
    ├── registry.lock              # Cross-process lock held by every mutation
    ├── v1_2026-10-23/
    │   ├── planets.parquet
    │   ├── ltr_model.joblib
    │   ├── manifest.json
    │   └── registry_entry.json    # Committed per-version metadata: a version exists only if this file is valid
    └── v1_2026-10-24/
        └── ...

Transactions (docs/adr/0008-registry-transactions.md):
- Every file is written through atomic_write_text(): a private temporary file in the same directory,
  fsync, os.replace, then (POSIX) fsync of the directory.
- Mutations (register_version, promote, rollback, recover) hold one cross-process FileLock and first
  run recovery. A promotion writes an intent ("pending") to registry.json, switches the pointer (the
  commit point), then records the history entry and clears the intent.
- Reads take no lock. Each read operation reads the pointer once and registry.json once; every status
  it returns is derived from the pointer it read. Separate calls are not one snapshot.
"""

import copy
import datetime
import enum
import json
import logging
import os
import platform
import re
import stat
import tempfile
import time
import uuid
from pathlib import Path, PureWindowsPath
from typing import Any, Dict, List, NamedTuple, Optional, Tuple, cast

from filelock import FileLock

from app.config import resolve_artifacts_dir
from app.integrity import sha256_file

logger = logging.getLogger(__name__)

REGISTRY_FILE = "registry.json"
POINTER_FILE = "active_version.txt"
ENTRY_FILE = "registry_entry.json"
LOCK_FILE = "registry.lock"
DEFAULT_LOCK_TIMEOUT = 30.0
NEW_FILE_MODE = 0o644  # a new file is readable like a normal checkout (git stores these files as 100644)
VERSION_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")

# Windows refuses to replace a file that another process holds open; only the rename is retried.
_REPLACE_RETRY_DELAYS = (0.02, 0.05, 0.1, 0.2, 0.4)
# Windows also refuses to OPEN a file while it is being replaced ("delete pending"); only the open is retried.
# Five attempts in all: four waits from the same backoff.
_OPEN_RETRY_DELAYS = _REPLACE_RETRY_DELAYS[:4]


class WriteOutcome(enum.Enum):
    SYNCED = "synced"  # replaced; on POSIX the directory entry was fsynced
    UNSYNCED = "unsynced"  # replaced (the new content is in place), but the rename is not known to be durable


class RegistryConflict(RuntimeError):
    """The pointer names neither side of the transaction that is changing it."""


class PromotionNotPerformed(OSError):
    """The promotion stopped before the commit point; the active version is unchanged."""


def _replace(src: Path, dst: Path) -> None:
    """os.replace, retried only for the Windows PermissionError raised while a reader holds the target open."""
    for delay in (*_REPLACE_RETRY_DELAYS, None):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if os.name != "nt" or delay is None:
                raise
            time.sleep(delay)


def _fsync_dir(directory: Path) -> None:
    """Make a rename in `directory` durable (POSIX). Windows cannot open a directory for fsync."""
    if os.name == "nt":
        return
    fd = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _read_text(path: Path) -> str:
    """Read a file that is replaced atomically.

    Windows: while os.replace swaps the file, opening it fails with PermissionError for a moment; only that
    open is retried (at most 5 attempts), then the last PermissionError propagates. Nothing else is retried:
    not other errors, not reading, not parsing. POSIX: one attempt (a rename never blocks an open there).
    """
    for delay in (*_OPEN_RETRY_DELAYS, None):
        try:
            f = open(path, "r", encoding="utf-8")
        except PermissionError:
            if os.name != "nt" or delay is None:
                raise
            time.sleep(delay)
            continue
        with f:
            return f.read()
    raise AssertionError("unreachable")  # the last attempt returns or raises


def _holds(path: Path, data: str) -> bool:
    try:
        return _read_text(path) == data
    except OSError:
        return False


def atomic_write_text(path: Path, data: str) -> WriteOutcome:
    """Replace `path` with `data` atomically. Readers see the old or the new file, never a mix.

    Raises only when the target does NOT hold the new content (nothing was committed). Once the target holds
    it, the write is committed: a failed directory fsync is reported as UNSYNCED, never as an error.
    """
    directory = path.parent
    try:
        mode = stat.S_IMODE(path.stat().st_mode)  # keep the target's permissions
    except FileNotFoundError:
        mode = NEW_FILE_MODE
    fd, tmp_name = tempfile.mkstemp(dir=directory, prefix=f"{path.name}.", suffix=".tmp")
    tmp = Path(tmp_name)
    # Phase A (prepare): nothing visible changes; any failure removes the private temporary file.
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(data)
            f.flush()
            os.chmod(tmp, mode)  # mkstemp creates 0600; the target must stay readable by its readers
            os.fsync(f.fileno())
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    # Phase B (switch): the outcome of a failed rename is checked, not assumed.
    try:
        _replace(tmp, path)
    except Exception:
        tmp.unlink(missing_ok=True)
        if not _holds(path, data):
            raise
        logger.warning("Replacing %s reported an error, but it holds the new content: committed", path.name)
        return WriteOutcome.UNSYNCED
    # Phase C (sync): the new content is in place; a failure here cannot undo that.
    try:
        _fsync_dir(directory)
    except OSError:
        logger.warning("Wrote %s, but could not fsync its directory: durability unconfirmed", path.name, exc_info=True)
        return WriteOutcome.UNSYNCED
    return WriteOutcome.SYNCED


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


class ModelRegistry:
    """
    Local-first model registry providing:
    1. Immutable artifact registration with SHA256 integrity checksums.
    2. Training provenance (hyperparameters, feature set, dataset fingerprint).
    3. Evaluation metric snapshots per version (NDCG@10, MAP, Precision@10).
    4. Promotion/rollback of active production version with audit trail.
    5. Lineage queries across all registered versions.
    """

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

    def _write_registry(self, registry: Dict[str, Any]) -> WriteOutcome:
        self.artifacts_dir.mkdir(parents=True, exist_ok=True)
        outcome = atomic_write_text(self.registry_path, json.dumps(registry, indent=2, default=str))
        self._registry = registry
        return outcome

    def _write_pointer(self, version: str) -> WriteOutcome:
        return atomic_write_text(self.pointer_path, version)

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

    def _lock(self) -> FileLock:
        self.artifacts_dir.mkdir(parents=True, exist_ok=True)
        return FileLock(str(self.artifacts_dir / LOCK_FILE), timeout=self.lock_timeout)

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

    # ── mutations ──────────────────────────────────────────────────────────────────────────────────────

    def register_version(
        self,
        version: str,
        model_path: str,
        parquet_path: str,
        training_config: Dict[str, Any],
        evaluation_metrics: Dict[str, Any],
        dataset_stats: Optional[Dict[str, Any]] = None,
        notes: str = "",
    ) -> Dict[str, Any]:
        """
        Register a new artifact version with full provenance metadata.

        Args:
            version: Artifact version tag (e.g. 'v1_2026-10-23'); its directory artifacts/<version>/ must exist.
            model_path: Path to the serialized LTR model (.joblib).
            parquet_path: Path to the compiled Parquet catalog.
            training_config: Hyperparameters, feature list, split strategy.
            evaluation_metrics: Offline benchmark results (NDCG@10, MAP, etc.).
            dataset_stats: Optional dataset-level statistics.
            notes: Free-text annotation for this version.

        Returns:
            The registered entry dictionary.
        """
        version_dir = self.artifacts_dir / version
        if not VERSION_PATTERN.fullmatch(version) or not version_dir.is_dir():
            raise ValueError(f"Cannot register '{version}': its artifact directory {version_dir} does not exist")

        model_file = Path(model_path)
        parquet_file = Path(parquet_path)

        entry = {
            "version": version,
            "registered_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "status": "registered",
            "artifacts": {
                "model": {
                    "path": str(model_file),
                    "sha256": self._compute_checksum(model_file) if model_file.exists() else None,
                    "size_bytes": model_file.stat().st_size if model_file.exists() else None,
                },
                "parquet": {
                    "path": str(parquet_file),
                    "sha256": self._compute_checksum(parquet_file) if parquet_file.exists() else None,
                    "size_bytes": parquet_file.stat().st_size if parquet_file.exists() else None,
                },
            },
            "training": training_config,
            "evaluation": evaluation_metrics,
            "dataset": dataset_stats or {},
            "environment": {
                "python_version": platform.python_version(),
                "platform": platform.system(),  # no host name or exact build: the entry is committed
            },
            "notes": notes,
        }

        with self._lock():
            self._recover_locked()
            registry = self._load_registry()
            # The committed entry first: from this moment the version is visible and complete.
            atomic_write_text(version_dir / ENTRY_FILE, json.dumps(entry, indent=2, default=str))
            registry["versions"][version] = entry
            self._write_registry(registry)  # a crash before this leaves a visible version the index lacks: harmless
        return entry

    def promote(self, version: str, reason: str = "") -> None:
        """
        Promote a registered version to active production status.

        Switches active_version.txt (the commit point) and records the audit trail entry. A failure before the
        commit changes nothing; after it the promotion is live, and an incomplete record is completed by recovery.
        """
        with self._lock():
            self._promote_locked(version, reason)

    def rollback(self, reason: str = "") -> Optional[str]:
        """
        Rollback to the previously active version.

        Returns the version rolled back to, or None if no history exists.
        """
        with self._lock():
            self._recover_locked()
            history = self._load_registry().get("promotion_history", [])
            if len(history) < 1:
                return None
            previous = history[-1].get("from_version")
            if previous and self._committed_entry(str(previous)) is not None:
                self._promote_locked(str(previous), reason=f"ROLLBACK: {reason}")
                return str(previous)
            return None

    def recover(self) -> None:
        """Complete or abort a transaction interrupted by a crash (every mutation also does this first)."""
        with self._lock():
            self._recover_locked()

    def _promote_locked(self, version: str, reason: str) -> None:
        self._recover_locked()
        registry = self._load_registry()
        if self._committed_entry(version) is None:
            raise ValueError(f"Version '{version}' is not registered in the model registry")

        previous = self._read_pointer()
        txn: Dict[str, Any] = {
            "txn_id": uuid.uuid4().hex,
            "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "from_version": previous,
            "to_version": version,
            "reason": reason,
        }

        # Step 2, intent. If it raises, registry.json does not hold it: nothing has changed.
        registry["pending"] = txn
        if self._write_registry(registry) is WriteOutcome.UNSYNCED:
            # The intent is on disk but may not be durable: do not switch the pointer on top of it.
            self._clear_pending(txn["txn_id"])
            raise PromotionNotPerformed(
                "the promotion intent could not be made durable; the active version is unchanged"
            )

        # Step 3, commit point: the pointer switch.
        try:
            pointer_outcome = self._write_pointer(version)
        except Exception:
            # atomic_write_text raises only if the pointer does not hold the new version. Check what it holds.
            current = self._read_pointer()
            if current == previous:
                try:
                    self._clear_pending(txn["txn_id"])
                except Exception:  # noqa: BLE001 - logged; recovery aborts it: the pointer still names from_version
                    logger.warning("Could not clear the aborted promotion intent", exc_info=True)
                raise
            raise RegistryConflict(
                f"active_version.txt names {current!r}, neither {previous!r} nor {version!r}; left for recovery"
            )

        if pointer_outcome is WriteOutcome.UNSYNCED:
            # Live in this process, durability unconfirmed: keep the intent so recovery decides from the pointer
            # that is actually found later. Never restore the old registry here.
            logger.warning(
                "Promoted %s; the pointer switch is not known to be durable, intent kept for recovery", version
            )
            return

        # Step 4, finalise. The promotion is live, so a failure here is not a failed promotion.
        try:
            self._finalize_locked(txn)
        except Exception:  # noqa: BLE001 - logged; the promotion is live and recovery completes its record
            logger.warning("Promoted %s; its registry record will be completed by recovery", version, exc_info=True)

    def _finalize_locked(self, txn: Dict[str, Any]) -> None:
        """Record a committed promotion. Idempotent: a txn_id already in the history is not added again."""
        registry = self._load_registry()
        history = registry.setdefault("promotion_history", [])
        if not any(h.get("txn_id") == txn["txn_id"] for h in history):
            for v, entry in registry.get("versions", {}).items():
                if v == txn["to_version"]:
                    entry["status"] = "production"
                elif entry.get("status") == "production":
                    entry["status"] = "archived"
            history.append({k: txn[k] for k in ("timestamp", "from_version", "to_version", "reason", "txn_id")})
        pending = registry.get("pending")
        if pending and pending.get("txn_id") == txn["txn_id"]:
            registry["pending"] = None
        self._write_registry(registry)

    def _clear_pending(self, txn_id: str) -> None:
        """Remove the intent `txn_id` without a history entry (an aborted promotion)."""
        registry = self._load_registry()
        pending = registry.get("pending")
        if pending and pending.get("txn_id") == txn_id:
            registry["pending"] = None
            self._write_registry(registry)

    def _recover_locked(self) -> None:
        """Resolve an interrupted promotion from the pointer that is actually on disk."""
        self._remove_orphaned_temporary_files()
        registry = self._load_registry()
        pending = registry.get("pending")
        if not pending:
            return
        pointer = self._read_pointer()
        if pointer == pending.get("to_version"):
            logger.warning("Recovery: completing promotion %s to %s", pending.get("txn_id"), pointer)
            self._finalize_locked(pending)
        elif pointer == pending.get("from_version"):
            logger.warning(
                "Recovery: aborting promotion %s; the pointer still names %s", pending.get("txn_id"), pointer
            )
            self._clear_pending(pending["txn_id"])
        else:
            logger.error(
                "Recovery: the pointer names %r, neither side of promotion %s (%r -> %r); the pointer wins",
                pointer,
                pending.get("txn_id"),
                pending.get("from_version"),
                pending.get("to_version"),
            )
            self._clear_pending(pending["txn_id"])

    def _remove_orphaned_temporary_files(self) -> None:
        """Delete temporary files of writers that crashed. Safe: the caller holds the lock."""
        for pattern in (f"{REGISTRY_FILE}.*.tmp", f"{POINTER_FILE}.*.tmp", f"*/{ENTRY_FILE}.*.tmp"):
            for orphan in self.artifacts_dir.glob(pattern):
                logger.warning("Removing orphaned temporary file %s", orphan.name)
                orphan.unlink(missing_ok=True)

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

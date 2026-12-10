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

import datetime
import json
import logging
import platform
import uuid
from pathlib import Path
from typing import Any, Dict, Optional

from filelock import FileLock

from app.ml.promotion_checks import check_promotable, refuse_missing_files
from app.ml.registry_io import WriteOutcome, atomic_write_text
from app.ml.registry_reads import ENTRY_FILE, LOCK_FILE, POINTER_FILE, REGISTRY_FILE, VERSION_PATTERN, RegistryReader

logger = logging.getLogger(__name__)


class RegistryConflict(RuntimeError):
    """The pointer names neither side of the transaction that is changing it."""


class PromotionNotPerformed(OSError):
    """The promotion stopped before the commit point; the active version is unchanged."""


class ModelRegistry(RegistryReader):
    """
    Local-first model registry providing:
    1. Immutable artifact registration with SHA256 integrity checksums.
    2. Training provenance (hyperparameters, feature set, dataset fingerprint).
    3. Evaluation metric snapshots per version (NDCG@10, MAP, Precision@10).
    4. Promotion/rollback of active production version with audit trail.
    5. Lineage queries across all registered versions.
    """

    def _write_registry(self, registry: Dict[str, Any]) -> WriteOutcome:
        self.artifacts_dir.mkdir(parents=True, exist_ok=True)
        outcome = atomic_write_text(self.registry_path, json.dumps(registry, indent=2, default=str))
        self._registry = registry
        return outcome

    def _write_pointer(self, version: str) -> WriteOutcome:
        return atomic_write_text(self.pointer_path, version)

    def _lock(self) -> FileLock:
        self.artifacts_dir.mkdir(parents=True, exist_ok=True)
        return FileLock(str(self.artifacts_dir / LOCK_FILE), timeout=self.lock_timeout)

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
        refuse_missing_files(version, {"model": model_file, "parquet": parquet_file})  # F1, before any write

        entry = {
            "version": version,
            "registered_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "status": "registered",
            "artifacts": {
                "model": {
                    "path": str(model_file),
                    "sha256": self._compute_checksum(model_file),
                    "size_bytes": model_file.stat().st_size,
                },
                "parquet": {
                    "path": str(parquet_file),
                    "sha256": self._compute_checksum(parquet_file),
                    "size_bytes": parquet_file.stat().st_size,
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
        entry = self._committed_entry(version)
        if entry is None:
            raise ValueError(f"Version '{version}' is not registered in the model registry")
        check_promotable(self.artifacts_dir, version, entry)  # under the lock, before any write (design doc, P0)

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

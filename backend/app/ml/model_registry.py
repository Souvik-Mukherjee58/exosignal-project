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
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from filelock import FileLock

from app.ml.promotion_checks import check_promotable, refuse_missing_files
from app.ml.promotion_history import (
    HISTORY_FILE,
    HistoryBroken,
    HistoryReport,
    PromotionHistory,
    genesis_record,
    record_from_txn,
    verify_history,
)
from app.ml.registry_entries import build_entry
from app.ml.registry_io import WriteOutcome, atomic_write_text
from app.ml.registry_reads import ENTRY_FILE, LOCK_FILE, VERSION_PATTERN, RegistryReader
from app.ml.registry_recovery import recover_locked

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

    # ── the promotion history (docs/design/d2-safe-promotion.md) ──────────────────────────────────────────

    def _history(self) -> PromotionHistory:
        return PromotionHistory(self.artifacts_dir / HISTORY_FILE)

    def _append_history_locked(self, record: Dict[str, Any]) -> None:
        """Append one record (a seam for the crash tests). The caller holds the lock."""
        self._history().append(record)

    def history_records(self) -> List[Dict[str, Any]]:
        """The complete history records, oldest first (read-only)."""
        return self._history().records()

    def verify_history(self) -> HistoryReport:
        """Read-only: the chain, its agreement with the pointer, and the active version's files against its record."""
        index, pointer = self._load_registry(), self._read_pointer()
        return verify_history(self._history(), index, pointer, self._committed_entry, self.artifacts_dir)

    def init_history(self, actor: str = "") -> None:
        """Write the genesis record from the current pointer, if the history is empty (`registry init`)."""
        with self._lock():
            self._recover_locked()
            if self._start_history_locked(self._read_pointer(), actor):
                registry = self._load_registry()
                registry["history_chain"] = True  # from now on a missing history file is an error (verify)
                self._write_registry(registry)

    def _start_history_locked(self, pointer: Optional[str], actor: str) -> bool:
        """Write the genesis record if the history is empty and a pointer exists; True if it did."""
        if self._history().exists() or not pointer:
            return False
        self._append_history_locked(genesis_record(pointer, self._committed_entry(pointer), actor))
        return True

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

        entry = build_entry(
            version, model_file, parquet_file, training_config, evaluation_metrics, dataset_stats, notes
        )

        with self._lock():
            self._recover_locked()
            registry = self._load_registry()
            # The committed entry first: from this moment the version is visible and complete.
            atomic_write_text(version_dir / ENTRY_FILE, json.dumps(entry, indent=2, default=str))
            registry["versions"][version] = entry
            self._write_registry(registry)  # a crash before this leaves a visible version the index lacks: harmless
        return entry

    def promote(self, version: str, reason: str = "", actor: str = "") -> None:
        """
        Promote a registered version to active production status.

        Switches active_version.txt (the commit point) and records the audit trail entry. A failure before the
        commit changes nothing; after it the promotion is live, and an incomplete record is completed by recovery.
        """
        with self._lock():
            self._promote_locked(version, reason, actor=actor)

    def rollback(self, reason: str = "", actor: str = "") -> Optional[str]:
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
                self._promote_locked(str(previous), reason=f"ROLLBACK: {reason}", action="rollback", actor=actor)
                return str(previous)
            return None

    def recover(self) -> None:
        """Complete or abort a transaction interrupted by a crash (every mutation also does this first)."""
        with self._lock():
            self._recover_locked()

    def _promote_locked(self, version: str, reason: str, action: str = "promote", actor: str = "") -> None:
        self._recover_locked()
        entry = self._committed_entry(version)
        if entry is None:
            raise ValueError(f"Version '{version}' is not registered in the model registry")
        check_promotable(self.artifacts_dir, version, entry)  # under the lock, before any write (design doc, P0)
        report = self._history().check_chain()
        if not report.ok:
            raise HistoryBroken(f"the promotion history does not verify: {report.problem}")

        previous = self._read_pointer()
        self._start_history_locked(previous, actor)  # P1: genesis, only on the first promotion of a deployment
        registry = self._load_registry()
        txn: Dict[str, Any] = {
            "txn_id": uuid.uuid4().hex,
            "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "from_version": previous,
            "to_version": version,
            "reason": reason,
            "action": action,
            "actor": actor,
            "hashes": {role: entry["artifacts"][role]["sha256"] for role in ("model", "parquet")},
        }

        # Step 2, intent. If it raises, registry.json does not hold it: nothing has changed. It also marks the
        # registry as keeping a history, so that a missing history file is reported by verify.
        registry["pending"] = txn
        registry["history_chain"] = True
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

        # Step 4, the history record (P4); step 5, finalise (P5). The promotion is live, so a failure in either is
        # not a failed promotion: recovery appends the record and finalises.
        try:
            self._record_locked(txn)
            self._finalize_locked(txn)
        except Exception:  # noqa: BLE001 - logged; the promotion is live and recovery completes its record
            logger.warning("Promoted %s; its registry record will be completed by recovery", version, exc_info=True)

    def _record_locked(self, txn: Dict[str, Any]) -> None:
        """Append the history record of a committed transaction once (keyed by txn_id); re-promoting the active
        version changes nothing, so it gets none."""
        if txn.get("from_version") != txn["to_version"] and not self._history().has_txn(txn["txn_id"]):
            self._append_history_locked(record_from_txn(txn))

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
        """Resolve an interrupted promotion from the pointer that is actually on disk (app/ml/registry_recovery.py)."""
        recover_locked(self)

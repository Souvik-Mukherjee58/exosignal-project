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

import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

from filelock import FileLock

from app.events import Event, log_event
from app.ml.promotion_history import (
    HISTORY_FILE,
    HistoryBroken,
    HistoryReport,
    PromotionHistory,
    effective_stack,
    genesis_record,
    record_from_txn,
    verify_history,
)
from app.ml.registry_entries import prepare_entry
from app.ml.registry_incident import incident_rollback_locked
from app.ml.registry_io import WriteOutcome, atomic_write_text
from app.ml.registry_reads import ENTRY_FILE, LOCK_FILE, RegistryReader
from app.ml.registry_recovery import recover_locked
from app.ml.registry_txn import PromotionNotPerformed as PromotionNotPerformed
from app.ml.registry_txn import RegistryConflict as RegistryConflict
from app.ml.registry_txn import change_reported, check_expected_active, promote_locked

logger = logging.getLogger(__name__)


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

    def legacy_history(self) -> List[Dict[str, Any]]:
        """The old promotion list kept in registry.json, oldest first (`registry history --legacy`; decision D2-Q1)."""
        return list(self._load_registry().get("promotion_history", []))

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
        if self._history().records() or not pointer:  # an empty file (a crash inside the first append) has none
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
        entry = prepare_entry(  # checks the directory and both files before anything is written
            version_dir,
            version,
            Path(model_path),
            Path(parquet_path),
            training_config,
            evaluation_metrics,
            dataset_stats,
            notes,
        )

        with self._lock():
            self._recover_locked()
            registry = self._load_registry()
            # The committed entry first: from this moment the version is visible and complete.
            atomic_write_text(version_dir / ENTRY_FILE, json.dumps(entry, indent=2, default=str))
            registry["versions"][version] = entry
            self._write_registry(registry)  # a crash before this leaves a visible version the index lacks: harmless
        return entry

    def promote(self, version: str, reason: str = "", actor: str = "", expected_active: Optional[str] = None) -> None:
        """
        Promote a registered version to active production status.

        Switches active_version.txt (the commit point) and records the audit trail entry. A failure before the
        commit changes nothing; after it the promotion is live, and an incomplete record is completed by recovery.
        With `expected_active`, it raises RegistryConflict, writing nothing, unless that version is active.
        """
        with change_reported(version), self._lock():
            self._promote_locked(version, reason, actor=actor, expected_active=expected_active)
        log_event(logger, logging.INFO, Event.MODEL_PROMOTED, "Promoted %s", version)

    def rollback(self, reason: str = "", actor: str = "", expected_active: Optional[str] = None) -> Optional[str]:
        """
        Roll back to the version below the top of the effective-version stack (the history replayed).

        Returns the version rolled back to, or None, with nothing written, when the stack has one entry.
        """
        with change_reported("the previous version"), self._lock():
            self._recover_locked()
            check_expected_active(self, expected_active)
            target = self._rollback_target_locked()
            if target is not None:
                self._promote_locked(target, reason=f"ROLLBACK: {reason}", action="rollback", actor=actor)
        if target is not None:
            log_event(logger, logging.WARNING, Event.MODEL_ROLLED_BACK, "Rolled back to %s", target)
        return target

    def _rollback_target_locked(self) -> Optional[str]:
        """The version below the stack's top; None if there is none. Refuses a history that does not verify."""
        history, pointer = self._history(), self._read_pointer()
        report = history.check_chain()
        if not report.ok:
            raise HistoryBroken(f"the promotion history does not verify: {report.problem}")
        records = history.records()
        stack = effective_stack(records) if records else [pointer] if pointer else []
        if stack and stack[-1] != pointer:
            raise HistoryBroken(f"the history's active version is {stack[-1]!r}, but the pointer names {pointer!r}")
        return stack[-2] if len(stack) > 1 else None

    def rollback_past_broken_history(self, version: str, expected_active: str, reason: str, actor: str = "") -> None:
        """Incident path (decision D2-Q2): roll back to `version` when the history is broken; the broken file is moved
        aside, never deleted, and a new chain starts (app/ml/registry_incident.py)."""
        with change_reported(version), self._lock():
            self._recover_locked()
            incident_rollback_locked(self, version, expected_active, reason, actor)
        log_event(logger, logging.WARNING, Event.MODEL_ROLLED_BACK, "Rolled back to %s past a broken history", version)

    def recover(self) -> None:
        """Complete or abort a transaction interrupted by a crash (every mutation also does this first)."""
        with self._lock():
            self._recover_locked()

    def _promote_locked(
        self, version: str, reason: str, action: str = "promote", actor: str = "", expected_active: Optional[str] = None
    ) -> None:
        promote_locked(self, version, reason, action, actor, expected_active)  # app/ml/registry_txn.py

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

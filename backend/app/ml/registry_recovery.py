"""Recovery of an interrupted promotion (docs/adr/0008-registry-transactions.md), run with the registry lock held.

Every mutation runs it first: temporary files of crashed writers are removed, then a pending intent is completed or
aborted from the pointer that is actually on disk.
"""

import logging
from typing import TYPE_CHECKING

from app.ml.registry_incident import INCIDENT, recover_incident
from app.ml.registry_reads import ENTRY_FILE, POINTER_FILE, REGISTRY_FILE

if TYPE_CHECKING:
    from app.ml.model_registry import ModelRegistry

logger = logging.getLogger("app.ml.model_registry")  # the recovery log lines keep their logger name


def remove_orphaned_temporary_files(registry: "ModelRegistry") -> None:
    """Delete temporary files of writers that crashed. Safe: the caller holds the lock."""
    for pattern in (f"{REGISTRY_FILE}.*.tmp", f"{POINTER_FILE}.*.tmp", f"*/{ENTRY_FILE}.*.tmp"):
        for orphan in registry.artifacts_dir.glob(pattern):
            logger.warning("Removing orphaned temporary file %s", orphan.name)
            orphan.unlink(missing_ok=True)


def recover_locked(registry: "ModelRegistry") -> None:
    """Resolve an interrupted promotion from the pointer that is actually on disk."""
    remove_orphaned_temporary_files(registry)
    removed = registry._history().repair_torn_tail()  # a crash during a history append (design doc, R2)
    if removed:
        logger.warning("Recovery: removed a partial last history line (%d bytes)", removed)
    pending = registry._load_registry().get("pending")
    if not pending:
        return
    pointer = registry._read_pointer()
    if pending.get("action") == INCIDENT:  # decision D2-Q2: app/ml/registry_incident.py
        recover_incident(registry, pending, pointer)
    elif pointer == pending.get("to_version"):
        logger.warning("Recovery: completing promotion %s to %s", pending.get("txn_id"), pointer)
        registry._record_locked(pending)
        registry._finalize_locked(pending)
    elif pointer == pending.get("from_version"):
        logger.warning("Recovery: aborting promotion %s; the pointer still names %s", pending.get("txn_id"), pointer)
        registry._clear_pending(pending["txn_id"])
    else:
        logger.error(
            "Recovery: the pointer names %r, neither side of promotion %s (%r -> %r); the pointer wins",
            pointer,
            pending.get("txn_id"),
            pending.get("from_version"),
            pending.get("to_version"),
        )
        registry._clear_pending(pending["txn_id"])

"""Rollback when the promotion history is broken (decision D2-Q2; docs/design/d2-safe-promotion.md).

A broken history (verify exit 4) makes promote and plain rollback refuse. During an incident the operator runs
`registry rollback --to V --expected-active A --broken-history-ack "<reason>"`. Under the lock it checks the
compare-and-swap and every promotion check on V, then:

    I1 intent in registry.json (action "incident": from, to, the broken file's SHA-256 and its new name)
    I2 the pointer switch to V (the commit point)
    I3 the broken file moved aside to promotion_history.broken-<UTC>.jsonl (os.replace; never deleted)
    I4 a new chain: its genesis names V and carries the reason and the broken file's SHA-256
    I5 finalise registry.json

Recovery (recover_incident): the pointer still names `from` -> abort (clear the intent; nothing else was
written). The pointer names `to` -> finish I3, I4 and I5, each skipped when already done, so a crash inside
recovery is followed by the same recovery again.
"""

import datetime
import logging
import os
import uuid
from typing import TYPE_CHECKING, Any, Dict

from app.integrity import sha256_file
from app.ml.promotion_checks import PromotionRefused, check_promotable
from app.ml.promotion_history import HISTORY_FILE, genesis_record
from app.ml.registry_io import WriteOutcome
from app.ml.registry_txn import PromotionNotPerformed, RegistryConflict, check_expected_active

if TYPE_CHECKING:
    from app.ml.model_registry import ModelRegistry

logger = logging.getLogger("app.ml.model_registry")
INCIDENT = "incident"


def _move_aside(registry: "ModelRegistry", txn: Dict[str, Any]) -> None:
    """I3: move the broken history aside, unless that is done. A seam for the crash tests."""
    history = registry.artifacts_dir / HISTORY_FILE
    aside = registry.artifacts_dir / txn["broken_history_file"]
    if history.exists() and not aside.exists() and not registry._history().has_txn(txn["txn_id"]):
        os.replace(history, aside)


def _write_genesis(registry: "ModelRegistry", txn: Dict[str, Any]) -> None:
    """I4: the new chain's genesis, unless it is written."""
    if registry._history().records():
        return
    record = genesis_record(txn["to_version"], registry._committed_entry(txn["to_version"]), txn["actor"])
    record.update(
        reason=txn["reason"],
        txn_id=txn["txn_id"],
        broken_history_file=txn["broken_history_file"],
        broken_history_sha256=txn["broken_history_sha256"],
    )
    registry._append_history_locked(record)


def _complete(registry: "ModelRegistry", txn: Dict[str, Any]) -> None:
    """I3-I5 after the commit point; each step is skipped when it is already done."""
    _move_aside(registry, txn)
    _write_genesis(registry, txn)
    registry._finalize_locked(txn)


def recover_incident(registry: "ModelRegistry", txn: Dict[str, Any], pointer: Any) -> None:
    """Complete or abort an interrupted incident rollback from the pointer on disk (the caller holds the lock)."""
    if pointer == txn["to_version"]:
        logger.warning("Recovery: completing incident rollback %s to %s", txn["txn_id"], pointer)
        _complete(registry, txn)
    else:
        logger.warning("Recovery: aborting incident rollback %s; the pointer names %r", txn["txn_id"], pointer)
        registry._clear_pending(txn["txn_id"])


def incident_rollback_locked(
    registry: "ModelRegistry", version: str, expected_active: str, reason: str, actor: str
) -> None:
    """Roll back to `version` past a broken history; the caller holds the lock and has run recovery."""
    if not reason.strip():
        raise ValueError("an incident rollback needs a reason (--broken-history-ack)")
    check_expected_active(registry, expected_active)
    report = registry.verify_history()
    if report.ok:
        raise PromotionRefused("the history verifies: use rollback without --broken-history-ack")
    entry = registry._committed_entry(version)
    if entry is None:
        raise ValueError(f"Version '{version}' is not registered in the model registry")
    check_promotable(registry.artifacts_dir, version, entry)
    history = registry.artifacts_dir / HISTORY_FILE
    now = datetime.datetime.now(datetime.timezone.utc)
    txn: Dict[str, Any] = {
        "txn_id": uuid.uuid4().hex,
        "timestamp": now.isoformat(),
        "from_version": expected_active,
        "to_version": version,
        "reason": reason,
        "action": INCIDENT,
        "actor": actor,
        "hashes": {role: entry["artifacts"][role]["sha256"] for role in ("model", "parquet")},
        "broken_history_file": f"promotion_history.broken-{now.strftime('%Y%m%dT%H%M%S%fZ')}.jsonl",
        "broken_history_sha256": sha256_file(history) if history.exists() else None,
        "broken_history_problem": report.problem,
    }
    index = registry._load_registry()
    index["pending"] = txn
    index["history_chain"] = True
    if registry._write_registry(index) is WriteOutcome.UNSYNCED:  # I1
        registry._clear_pending(txn["txn_id"])
        raise PromotionNotPerformed("the incident intent could not be made durable; the active version is unchanged")
    try:
        outcome = registry._write_pointer(version)  # I2, the commit point
    except Exception:
        if registry._read_pointer() != expected_active:
            raise RegistryConflict("active_version.txt changed during the incident rollback; left for recovery")
        registry._clear_pending(txn["txn_id"])
        raise
    logger.error(
        "Incident rollback %s -> %s past a broken history (%s); moved to %s (sha256 %s); reason: %s",
        expected_active,
        version,
        report.problem,
        txn["broken_history_file"],
        txn["broken_history_sha256"],
        reason,
    )
    if outcome is WriteOutcome.UNSYNCED:
        return  # live; recovery finishes I3-I5 from the pointer it finds
    _complete(registry, txn)  # I3-I5, the same idempotent steps recovery runs

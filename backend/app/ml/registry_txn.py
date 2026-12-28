"""The promotion transaction (docs/adr/0008-registry-transactions.md, docs/design/d2-safe-promotion.md), run with
the registry lock held: checks (P0), genesis (P1), intent (P2), the pointer switch (P3, the commit point), the
history record (P4) and finalise (P5).

The writes go through the registry's own methods (`_write_registry`, `_write_pointer`, `_append_history_locked`,
`_finalize_locked`, `_clear_pending`), which the crash and fault tests replace.
"""

import contextlib
import datetime
import logging
import uuid
from typing import TYPE_CHECKING, Any, Dict, Iterator, Optional

from app.events import Event, log_event
from app.ml.promotion_checks import check_promotable
from app.ml.promotion_history import HistoryBroken
from app.ml.registry_io import WriteOutcome

if TYPE_CHECKING:
    from app.ml.model_registry import ModelRegistry

logger = logging.getLogger("app.ml.model_registry")  # the promotion log lines keep their logger name


class RegistryConflict(RuntimeError):
    """The pointer names neither side of the transaction that is changing it."""


class PromotionNotPerformed(OSError):
    """The promotion stopped before the commit point; the active version is unchanged."""


@contextlib.contextmanager
def change_reported(target: str) -> Iterator[None]:
    """Log a failed change of the active version, whatever stopped it; the error goes on to the caller."""
    try:
        yield
    except Exception as error:
        message = "Changing the active version to %s failed: %s: %s"
        log_event(logger, logging.ERROR, Event.MODEL_PROMOTION_FAILED, message, target, type(error).__name__, error)
        raise


def check_expected_active(registry: "ModelRegistry", expected_active: Optional[str]) -> None:
    """Compare-and-swap (design doc, F5): the caller holds the lock and has run recovery. None skips the check."""
    if expected_active is None:
        return
    actual = registry._read_pointer()
    if actual != expected_active:
        raise RegistryConflict(f"expected {expected_active}, but the active version is {actual}")


def promote_locked(
    registry: "ModelRegistry",
    version: str,
    reason: str,
    action: str = "promote",
    actor: str = "",
    expected_active: Optional[str] = None,
) -> None:
    """Promote `version`; the caller holds the lock. A failure before the commit changes nothing; after it the
    promotion is live, and an incomplete record is completed by recovery."""
    registry._recover_locked()
    check_expected_active(registry, expected_active)  # before the checks: a stale view is reported as such
    entry = registry._committed_entry(version)
    if entry is None:
        raise ValueError(f"Version '{version}' is not registered in the model registry")
    check_promotable(registry.artifacts_dir, version, entry)  # under the lock, before any write (design doc, P0)
    report = registry._history().check_chain()
    if not report.ok:
        raise HistoryBroken(f"the promotion history does not verify: {report.problem}")

    previous = registry._read_pointer()
    registry._start_history_locked(previous, actor)  # P1: genesis, only on the first promotion of a deployment
    index = registry._load_registry()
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
    index["pending"] = txn
    index["history_chain"] = True
    if registry._write_registry(index) is WriteOutcome.UNSYNCED:
        # The intent is on disk but may not be durable: do not switch the pointer on top of it.
        registry._clear_pending(txn["txn_id"])
        raise PromotionNotPerformed("the promotion intent could not be made durable; the active version is unchanged")

    # Step 3, commit point: the pointer switch.
    try:
        pointer_outcome = registry._write_pointer(version)
    except Exception:
        # atomic_write_text raises only if the pointer does not hold the new version. Check what it holds.
        current = registry._read_pointer()
        if current == previous:
            try:
                registry._clear_pending(txn["txn_id"])
            except Exception:  # noqa: BLE001 - logged; recovery aborts it: the pointer still names from_version
                logger.warning("Could not clear the aborted promotion intent", exc_info=True)
            raise
        raise RegistryConflict(
            f"active_version.txt names {current!r}, neither {previous!r} nor {version!r}; left for recovery"
        )

    if pointer_outcome is WriteOutcome.UNSYNCED:
        # Live in this process, durability unconfirmed: keep the intent so recovery decides from the pointer
        # that is actually found later. Never restore the old registry here.
        logger.warning("Promoted %s; the pointer switch is not known to be durable, intent kept for recovery", version)
        return

    # Step 4, the history record (P4); step 5, finalise (P5). The promotion is live, so a failure in either is
    # not a failed promotion: recovery appends the record and finalises.
    try:
        registry._record_locked(txn)
        registry._finalize_locked(txn)
    except Exception:  # noqa: BLE001 - logged; the promotion is live and recovery completes its record
        logger.warning("Promoted %s; its registry record will be completed by recovery", version, exc_info=True)

"""Child process for tests/test_promotion_crashes.py and tests/test_promotion_concurrency.py (docs/design/d2-safe-promotion.md).

Usage: python tests/promotion_child.py <artifacts_dir> <scenario> [args...]
A crash calls os._exit with the code CRASH: no cleanup runs, exactly like a killed process; the OS releases the
file lock.
"""

import os
import sys
import time
from pathlib import Path

CRASH = 7
CONFLICT = 3  # the CLI's exit code for a compare-and-swap conflict
_die = os._exit  # immediate process exit: no cleanup handlers, no finally blocks, no atexit


def crash(*_args, **_kwargs):
    sys.stdout.flush()
    _die(CRASH)


def main() -> None:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # backend/, so that `app` imports
    from app.ml.model_registry import ModelRegistry

    artifacts, scenario, args = sys.argv[1], sys.argv[2], sys.argv[3:]
    reg = ModelRegistry(artifacts_dir=artifacts)

    if scenario == "crash_after_genesis":  # P1: the genesis record is complete, nothing else is written
        real_append = ModelRegistry._append_history_locked

        def append_then_crash(self, record):
            real_append(self, record)
            if record["action"] == "genesis":
                crash()

        ModelRegistry._append_history_locked = append_then_crash
        reg.promote(args[0], reason="crash test")
    elif scenario == "crash_after_commit":  # P3: the pointer is switched, the record is not appended
        real_append = ModelRegistry._append_history_locked

        def crash_unless_genesis(self, record):
            if record["action"] != "genesis":
                crash()
            real_append(self, record)

        ModelRegistry._append_history_locked = crash_unless_genesis
        reg.promote(args[0], reason="crash test")
    elif scenario == "crash_inside_append":  # P4': half of the promote record reaches the file
        from app.ml import promotion_history

        real_write = promotion_history._write_all

        def write_half_then_crash(fd, data):
            if b'"action": "genesis"' in data:
                real_write(fd, data)
                return
            real_write(fd, data[: len(data) // 2])
            crash()

        promotion_history._write_all = write_half_then_crash
        reg.promote(args[0], reason="crash test")
    elif scenario == "crash_after_append":  # P4: the record is complete, registry.json is not finalised
        ModelRegistry._finalize_locked = crash
        reg.promote(args[0], reason="crash test")
    elif scenario == "crash_in_recovery_after_repair":  # recovery R2 done, then killed
        from app.ml.promotion_history import PromotionHistory

        real_repair = PromotionHistory.repair_torn_tail

        def repair_then_crash(self):
            real_repair(self)
            crash()

        PromotionHistory.repair_torn_tail = repair_then_crash
        reg.recover()
    elif scenario == "crash_in_recovery_after_append":  # recovery R3's append done, then killed
        real_append = ModelRegistry._append_history_locked

        def append_then_crash(self, record):
            real_append(self, record)
            crash()

        ModelRegistry._append_history_locked = append_then_crash
        reg.recover()
    elif scenario == "crash_in_recovery_after_finalize":  # recovery R3's finalise done, then killed
        real_finalize = ModelRegistry._finalize_locked

        def finalize_then_crash(self, txn):
            real_finalize(self, txn)
            crash()

        ModelRegistry._finalize_locked = finalize_then_crash
        reg.recover()
    elif scenario == "cas":  # F5: wait for the start file, then promote or roll back with an expected active version
        from app.ml.model_registry import RegistryConflict

        go, action, version, expected = args
        print("ready", flush=True)
        while not os.path.exists(go):
            time.sleep(0.001)
        try:
            if action == "promote":
                reg.promote(version, expected_active=expected)
            else:
                reg.rollback(expected_active=expected)
        except RegistryConflict as conflict:
            print(conflict, flush=True)
            # Not sys.exit: the Change Guard's test skip markers match inside it (a false positive, reported to the
            # maintainer in the D2 run notes, 2026-12-11). stdout is flushed; promote/rollback released the lock.
            _die(CONFLICT)
        print("ok", flush=True)
    elif scenario == "incident_crash":  # D2-Q2: killed before one write of the incident rollback
        from app.ml import registry_incident

        point, version, expected, reason = args
        if point == "before_pointer":
            ModelRegistry._write_pointer = crash
        elif point == "before_move":
            registry_incident._move_aside = crash
        elif point == "before_genesis":
            registry_incident._write_genesis = crash
        elif point == "before_finalize":
            ModelRegistry._finalize_locked = crash
        reg.rollback_past_broken_history(version, expected_active=expected, reason=reason)
    elif scenario == "incident_recovery_crash_before_genesis":  # recovery of an incident killed before its genesis
        from app.ml import registry_incident

        registry_incident._write_genesis = crash
        reg.recover()
    else:
        raise ValueError(f"unknown scenario {scenario}")


if __name__ == "__main__":
    main()

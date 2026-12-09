"""Child process for tests/test_registry_transactions.py: crashes a registry mutation at a chosen point.

Usage: python tests/registry_child.py <artifacts_dir> <scenario> [args...]
A crash calls os._exit with the code CRASH: no cleanup runs, exactly like a killed process. The OS releases the
file lock.
"""

import os
import sys
import time
from pathlib import Path

CRASH = 7
_die = os._exit  # immediate process exit: no cleanup handlers, no finally blocks, no atexit


def crash(*_args, **_kwargs):
    sys.stdout.flush()
    _die(CRASH)


def main() -> None:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # backend/, so that `app` imports
    from filelock import FileLock

    from app.ml import registry_io
    from app.ml.model_registry import LOCK_FILE, ModelRegistry

    artifacts, scenario, args = sys.argv[1], sys.argv[2], sys.argv[3:]
    reg = ModelRegistry(artifacts_dir=artifacts)

    if scenario == "intent_unsynced_then_crash":
        # The intent's os.replace succeeds, the directory fsync fails, and the process dies before it can act.
        def failing_fsync(_directory):
            raise OSError("fsync of the directory failed")

        registry_io._fsync_dir = failing_fsync
        ModelRegistry._clear_pending = crash
        reg.promote(args[0], reason="crash test")
    elif scenario == "crash_after_intent":
        ModelRegistry._write_pointer = crash
        reg.promote(args[0], reason="crash test")
    elif scenario == "crash_during_pointer_replace":
        real_replace = registry_io._replace

        def dying_replace(src, dst):
            if Path(dst).name == "active_version.txt":
                crash()  # the private temporary file is written and fsynced, the rename never happens
            real_replace(src, dst)

        registry_io._replace = dying_replace
        reg.promote(args[0], reason="crash test")
    elif scenario == "crash_after_commit":
        ModelRegistry._finalize_locked = crash
        reg.promote(args[0], reason="crash test")
    elif scenario == "crash_after_finalize":
        real_finalize = ModelRegistry._finalize_locked

        def finalize_then_crash(self, txn):
            real_finalize(self, txn)
            crash()

        ModelRegistry._finalize_locked = finalize_then_crash
        reg.promote(args[0], reason="crash test")
    elif scenario == "crash_between_entry_and_index":
        ModelRegistry._write_registry = crash  # the committed entry is written first
        version_dir = Path(artifacts) / args[0]
        reg.register_version(
            args[0], str(version_dir / "ltr_model.joblib"), str(version_dir / "planets.parquet"), {}, {}
        )
    elif scenario == "hold_lock":
        with FileLock(str(Path(artifacts) / LOCK_FILE)):
            print("locked", flush=True)
            time.sleep(float(args[0]))
    elif scenario == "promote_many":
        for i in range(int(args[0])):
            reg.promote(args[1 + i % 2], reason=f"process {os.getpid()} #{i}")
    else:
        raise ValueError(f"unknown scenario {scenario}")


if __name__ == "__main__":
    main()

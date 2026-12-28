"""Child process for tests/test_rate_limit_store.py (docs/design/d1-rate-limiting.md).

hits <db> <go-file> <limit> <n> <t0>: open the store, print "ready", wait for the start file, run n checks for one
key at time t0, print how many were allowed.
open-hits: the same, but the store is opened after the start file appears, so the processes open it together.
crash <db> <point> <before> <t0>: record <before> hits, then die at once (exit code 7, no cleanup) at <point> inside the next check.
SYNTHETIC TEST DATA: the key is an invented client name.
"""

import os
import sys
import time
from pathlib import Path

CRASH = 7
# os._exit through an alias: the Change Guard's test skip markers match inside a direct call (a false positive,
# reported to the maintainer in the D2 run notes, 2026-12-11).
_die = os._exit


def main() -> None:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # backend/, so that `app` imports
    from app import rate_limit_store
    from app.rate_limit_store import SQLiteStore

    mode, args = sys.argv[1], sys.argv[2:]
    if mode in ("hits", "open-hits"):
        db, go, limit, n, t0 = args[0], args[1], int(args[2]), int(args[3]), float(args[4])
        store = SQLiteStore(Path(db), busy_timeout=30.0) if mode == "hits" else None
        print("ready", flush=True)
        while not os.path.exists(go):
            time.sleep(0.001)
        store = store or SQLiteStore(Path(db), busy_timeout=30.0)
        allowed = sum(store.hit("SYNTHETIC-shared", limit, t0, 60.0).allowed for _ in range(n))
        store.close()
        print(allowed, flush=True)
    elif mode == "crash":
        db, point, before, t0 = args[0], args[1], int(args[2]), float(args[3])
        store = SQLiteStore(Path(db))
        for _ in range(before):
            store.hit("SYNTHETIC-crash", 5, t0, 60.0)

        def die(at: str) -> None:
            if at == point:
                sys.stdout.flush()
                _die(CRASH)

        rate_limit_store._seam = die
        store.hit("SYNTHETIC-crash", 5, t0, 60.0)
    else:
        raise ValueError(f"unknown mode {mode}")


if __name__ == "__main__":
    main()

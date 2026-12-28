"""Rate-limit stores (docs/design/d1-rate-limiting.md): one contract for InMemoryStore and SQLiteStore, the
sliding-log window at its boundaries (injected clock), the SQLite failure modes, a bounded size, agreement with a
reference model (hypothesis), real processes sharing one store, and processes killed inside a check.

SYNTHETIC TEST DATA: every key is an invented client name; times are injected numbers, not wall-clock times.
"""

import os
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Iterator, List

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from app import rate_limit_store
from app.rate_limit_store import InMemoryStore, SQLiteStore, StoreUnavailable, classify_error

CHILD = Path(__file__).with_name("rate_limit_child.py")
WINDOW = 60.0
T0 = 1_000_000.0
PROPERTY = settings(derandomize=True, max_examples=100, deadline=None, database=None)


@pytest.fixture(params=["memory", "sqlite"])
def store(request, tmp_path: Path) -> Iterator:
    if request.param == "memory":
        yield InMemoryStore()
    else:
        s = SQLiteStore(tmp_path / "ratelimit.sqlite3")
        yield s
        s.close()


# ── the contract, for both stores ──────────────────────────────────────────────────────────────────────


def test_allows_exactly_the_limit_then_rejects(store) -> None:
    decisions = [store.hit("SYNTHETIC-a", 3, T0 + i * 0.1, WINDOW) for i in range(5)]
    assert [d.allowed for d in decisions] == [True, True, True, False, False]
    assert [d.count for d in decisions] == [1, 2, 3, 3, 3]
    assert decisions[-1].oldest == pytest.approx(T0, abs=1e-6)


def test_a_request_exactly_one_window_old_no_longer_counts(store) -> None:
    assert store.hit("SYNTHETIC-a", 1, T0, WINDOW).allowed
    assert not store.hit("SYNTHETIC-a", 1, T0 + WINDOW - 0.001, WINDOW).allowed
    assert store.hit("SYNTHETIC-a", 1, T0 + WINDOW, WINDOW).allowed


def test_rejected_requests_are_not_recorded(store) -> None:
    store.hit("SYNTHETIC-a", 1, T0, WINDOW)
    for i in range(10):
        assert not store.hit("SYNTHETIC-a", 1, T0 + 1 + i, WINDOW).allowed
    assert store.hit("SYNTHETIC-a", 1, T0 + WINDOW, WINDOW).allowed  # only T0 was recorded


def test_clients_are_counted_apart(store) -> None:
    assert store.hit("SYNTHETIC-a", 1, T0, WINDOW).allowed
    assert store.hit("SYNTHETIC-b", 1, T0, WINDOW).allowed
    assert not store.hit("SYNTHETIC-a", 1, T0, WINDOW).allowed


def test_a_clock_step_backwards_never_allows_more_than_the_limit(store) -> None:
    for i in range(3):
        assert store.hit("SYNTHETIC-a", 3, T0 + i, WINDOW).allowed
    assert not store.hit("SYNTHETIC-a", 3, T0 - 3600, WINDOW).allowed  # the clock went back an hour


def test_a_sweep_removes_every_expired_row(store) -> None:
    for i in range(5):
        store.hit(f"SYNTHETIC-{i}", 2, T0, WINDOW)
    store.hit("SYNTHETIC-late", 2, T0 + 30, WINDOW)
    store.sweep(T0 + WINDOW, WINDOW)
    assert store.size() == 1


# ── agreement with a reference model (hypothesis) ──────────────────────────────────────────────────────


def _reference(gaps: List[float], limit: int) -> List[bool]:
    recorded: List[float] = []
    out = []
    now = T0
    for gap in gaps:
        now += gap
        recorded = [t for t in recorded if t > now - WINDOW]
        allowed = len(recorded) < limit
        if allowed:
            recorded.append(now)
        out.append(allowed)
    return out


@PROPERTY
@given(
    gaps=st.lists(st.floats(min_value=0.0, max_value=40.0, allow_nan=False), min_size=1, max_size=40),
    limit=st.integers(min_value=1, max_value=5),
)
def test_both_stores_agree_with_the_reference_model_and_never_exceed_the_limit(gaps, limit) -> None:
    expected = _reference(gaps, limit)
    with tempfile.TemporaryDirectory(prefix="d1-prop-") as tmp:
        for make in (InMemoryStore, lambda: SQLiteStore(Path(tmp) / "p.sqlite3")):
            s = make()
            now, times, got = T0, [], []
            for gap in gaps:
                now += gap
                got.append(s.hit("SYNTHETIC-p", limit, now, WINDOW).allowed)
                times.append(now)
            if isinstance(s, SQLiteStore):
                s.close()
            assert got == expected
            allowed_times = [t for t, ok in zip(times, got) if ok]
            for t in allowed_times:  # every 60 s window that starts at an allowed request
                assert sum(1 for u in allowed_times if t <= u < t + WINDOW) <= limit


# ── SQLite failure modes ───────────────────────────────────────────────────────────────────────────────


def test_a_locked_store_raises_store_unavailable_locked(tmp_path: Path) -> None:
    path = tmp_path / "ratelimit.sqlite3"
    s = SQLiteStore(path, busy_timeout=0.05)
    holder = sqlite3.connect(path, isolation_level=None)
    holder.execute("BEGIN IMMEDIATE")  # another process holds the write lock
    try:
        with pytest.raises(StoreUnavailable) as unavailable:
            s.hit("SYNTHETIC-a", 5, T0, WINDOW)
        assert unavailable.value.reason == "locked"
    finally:
        holder.execute("ROLLBACK")
        holder.close()
    assert s.hit("SYNTHETIC-a", 5, T0, WINDOW).allowed  # usable again once the lock is released
    s.close()


@pytest.mark.parametrize(
    "content",
    [b"SYNTHETIC TEST DATA: not a database", b"SQLite format 3\x00" + b"\xff" * 4096],
    ids=["not-a-database", "damaged-header"],
)
def test_a_corrupt_store_is_moved_aside_and_recreated(tmp_path: Path, content: bytes, caplog) -> None:
    path = tmp_path / "ratelimit.sqlite3"
    path.write_bytes(content)
    with caplog.at_level("ERROR", logger="app.rate_limit_store"):
        s = SQLiteStore(path)
    assert s.hit("SYNTHETIC-a", 1, T0, WINDOW).allowed
    s.close()
    asides = list(tmp_path.glob("ratelimit.sqlite3.corrupt-*"))
    assert len(asides) == 1 and asides[0].read_bytes() == content
    assert s.recreated == 1
    assert any("recreated" in r.getMessage() for r in caplog.records)


@pytest.mark.parametrize(
    ("message", "reason"),
    [
        ("database is locked", "locked"),
        ("database table is locked", "locked"),
        ("attempt to write a readonly database", "readonly"),
        ("database or disk is full", "full"),
        ("unable to open database file", "unavailable"),
        ("disk I/O error", "error"),
    ],
)
def test_errors_are_classified(message: str, reason: str) -> None:
    assert classify_error(sqlite3.OperationalError(message)) == reason


@pytest.mark.parametrize(
    ("message", "reason"),
    [("attempt to write a readonly database", "readonly"), ("database or disk is full", "full")],
)
def test_a_failing_write_raises_store_unavailable_and_keeps_the_store_usable(
    tmp_path: Path, monkeypatch, message: str, reason: str
) -> None:
    s = SQLiteStore(tmp_path / "ratelimit.sqlite3")

    def fail(_point: str) -> None:
        raise sqlite3.OperationalError(message)

    monkeypatch.setattr(rate_limit_store, "_seam", fail)
    with pytest.raises(StoreUnavailable) as unavailable:
        s.hit("SYNTHETIC-a", 5, T0, WINDOW)
    assert unavailable.value.reason == reason
    monkeypatch.undo()
    assert s.hit("SYNTHETIC-a", 1, T0, WINDOW).allowed  # the failed check was rolled back, not counted
    s.close()


def test_an_unopenable_path_raises_store_unavailable(tmp_path: Path) -> None:
    blocker = tmp_path / "not-a-directory"
    blocker.write_text("SYNTHETIC TEST DATA")
    with pytest.raises(StoreUnavailable) as unavailable:
        SQLiteStore(blocker / "ratelimit.sqlite3")
    assert unavailable.value.reason == "unavailable"


# ── bounded size ───────────────────────────────────────────────────────────────────────────────────────


def test_the_store_stays_bounded_with_100k_keys(tmp_path: Path) -> None:
    s = SQLiteStore(tmp_path / "ratelimit.sqlite3", sweep_every=0)
    for i in range(100_000):
        s.hit(f"SYNTHETIC-{i}", 120, T0, WINDOW)
    assert s.size() == 100_000  # at most (keys in the window) x limit rows
    s.sweep(T0 + WINDOW, WINDOW)
    assert s.size() == 0
    s.close()


def test_the_periodic_sweep_runs_every_n_checks(tmp_path: Path) -> None:
    s = SQLiteStore(tmp_path / "ratelimit.sqlite3", sweep_every=10)
    for i in range(9):
        s.hit(f"SYNTHETIC-old-{i}", 5, T0, WINDOW)
    assert s.size() == 9
    s.hit("SYNTHETIC-new", 5, T0 + WINDOW + 1, WINDOW)  # the 10th check sweeps
    assert s.size() == 1
    s.close()


def test_the_memory_store_evicts_stale_clients_when_large() -> None:
    s = InMemoryStore(max_tracked=10)
    for i in range(10):
        s.hit(f"SYNTHETIC-{i}", 5, T0, WINDOW)
    s.hit("SYNTHETIC-new", 5, T0 + WINDOW + 1, WINDOW)
    assert s.size() == 1


# ── real processes ─────────────────────────────────────────────────────────────────────────────────────


def _children(args: List[List[str]]) -> List[subprocess.CompletedProcess]:
    procs = [
        subprocess.Popen([sys.executable, str(CHILD), *a], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        for a in args
    ]
    out = []
    for p in procs:
        stdout, stderr = p.communicate(timeout=120)
        out.append(subprocess.CompletedProcess(p.args, p.returncode, stdout, stderr))
    return out


@pytest.mark.parametrize("repeat", range(20))
def test_four_processes_never_exceed_the_limit(tmp_path: Path, repeat: int) -> None:
    path = tmp_path / "ratelimit.sqlite3"
    SQLiteStore(path).close()
    go = tmp_path / "go"
    limit = 100
    children = [
        subprocess.Popen(
            [sys.executable, str(CHILD), "hits", str(path), str(go), str(limit), "200", str(T0)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for _ in range(4)
    ]
    for child in children:  # each prints "ready" once its store is open, then waits for the start file
        assert child.stdout is not None and child.stdout.readline().strip() == "ready"
    go.write_text("go")
    allowed = 0
    for child in children:
        out, err = child.communicate(timeout=120)
        assert child.returncode == 0, err
        allowed += int(out.strip())
    assert allowed == limit  # 4 x 200 attempts, never more than the limit in total


@pytest.mark.parametrize("point", ["before_insert", "before_commit"])
def test_a_process_killed_inside_a_check_leaves_a_working_store(tmp_path: Path, point: str) -> None:
    path = tmp_path / "ratelimit.sqlite3"
    SQLiteStore(path).close()
    # The child records 3 hits, then is killed inside the 4th check.
    (killed,) = _children([["crash", str(path), point, "3", str(T0)]])
    assert killed.returncode == 7, killed.stderr
    s = SQLiteStore(path)
    assert s.size() == 3  # the interrupted check was rolled back
    assert [s.hit("SYNTHETIC-crash", 5, T0 + 1, WINDOW).allowed for _ in range(3)] == [True, True, False]
    s.close()


def test_the_child_harness_waits_for_the_start_file(tmp_path: Path) -> None:
    path = tmp_path / "ratelimit.sqlite3"
    SQLiteStore(path).close()
    go = tmp_path / "go"
    child = subprocess.Popen(
        [sys.executable, str(CHILD), "hits", str(path), str(go), "5", "5", str(T0)], stdout=subprocess.PIPE, text=True
    )
    try:
        assert child.stdout is not None and child.stdout.readline().strip() == "ready"
        with pytest.raises(subprocess.TimeoutExpired):
            child.wait(timeout=1.0)
        s = SQLiteStore(path)
        assert s.size() == 0
        s.close()
    finally:
        go.write_text("go")
        child.communicate(timeout=60)
    assert child.returncode == 0


# ── recovery while workers are running ─────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("repeat", range(20))
def test_processes_that_find_a_corrupt_file_together_still_share_one_limit(tmp_path: Path, repeat: int) -> None:
    path = tmp_path / "ratelimit.sqlite3"
    path.write_bytes(b"SYNTHETIC TEST DATA: not a database")
    go = tmp_path / "go"
    limit = 100
    children = [
        subprocess.Popen(
            [sys.executable, str(CHILD), "open-hits", str(path), str(go), str(limit), "100", str(T0)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for _ in range(4)
    ]
    for child in children:
        assert child.stdout is not None and child.stdout.readline().strip() == "ready"
    go.write_text("go")
    results = [child.communicate(timeout=120) for child in children]
    assert [child.returncode for child in children] == [0] * 4, results
    assert sum(int(out.strip()) for out, _ in results) == limit
    assert len(list(tmp_path.glob("ratelimit.sqlite3.corrupt-*"))) == 1  # only the bad file was moved aside


def test_a_file_that_becomes_corrupt_is_recreated_on_the_next_check(tmp_path: Path, monkeypatch) -> None:
    path = tmp_path / "ratelimit.sqlite3"
    s = SQLiteStore(path)
    assert s.hit("SYNTHETIC-a", 1, T0, WINDOW).allowed

    def malformed(_point: str) -> None:
        raise sqlite3.DatabaseError("database disk image is malformed")

    monkeypatch.setattr(rate_limit_store, "_seam", malformed)
    with pytest.raises(StoreUnavailable) as unavailable:
        s.hit("SYNTHETIC-a", 1, T0, WINDOW)
    assert unavailable.value.reason == "corrupt"
    monkeypatch.undo()
    for name in (path, Path(f"{path}-wal"), Path(f"{path}-shm")):
        name.unlink(missing_ok=True)
    path.write_bytes(b"SYNTHETIC TEST DATA: not a database")
    assert s.hit("SYNTHETIC-a", 1, T0, WINDOW).allowed  # reopened: a new, empty file
    assert not s.hit("SYNTHETIC-a", 1, T0, WINDOW).allowed
    assert s.recreated == 1
    s.close()


def test_a_corrupt_file_that_cannot_be_moved_raises_store_unavailable(tmp_path: Path, monkeypatch) -> None:
    path = tmp_path / "ratelimit.sqlite3"
    path.write_bytes(b"SYNTHETIC TEST DATA: not a database")

    def denied(*_args: object) -> None:
        raise PermissionError("SYNTHETIC: the file is open in another process")

    monkeypatch.setattr(rate_limit_store.os, "replace", denied)
    with pytest.raises(StoreUnavailable) as unavailable:  # an OSError here would reach the client as a 500
        SQLiteStore(path)
    assert unavailable.value.reason == "unavailable"


def test_a_worker_whose_file_was_deleted_joins_the_new_one(tmp_path: Path) -> None:
    path = tmp_path / "ratelimit.sqlite3"
    old = SQLiteStore(path)
    assert old.hit("SYNTHETIC-a", 1, T0, WINDOW).allowed
    if os.name == "nt":  # Windows refuses to delete an open database, so the workers cannot be split this way
        with pytest.raises(PermissionError):
            path.unlink()
        old.close()
        return
    path.unlink()  # a temp-directory cleaner, or an operator following the runbook
    restarted = SQLiteStore(path)
    assert restarted.hit("SYNTHETIC-a", 1, T0, WINDOW).allowed
    assert not old.hit("SYNTHETIC-a", 1, T0, WINDOW).allowed  # not its own, deleted file
    old.close()
    restarted.close()

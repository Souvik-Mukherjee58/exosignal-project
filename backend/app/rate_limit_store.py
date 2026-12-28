"""Where the rate limiter counts requests (docs/design/d1-rate-limiting.md).

Both stores keep a sliding log per client key: a request at `now` is allowed if fewer than `limit` of the key's
recorded requests are newer than `now - window`, and only allowed requests are recorded. `InMemoryStore` is one
process's dict (each uvicorn worker has its own); `SQLiteStore` is one SQLite file in WAL mode shared by every
worker on the machine, where each check is one `BEGIN IMMEDIATE` transaction, so two processes cannot both take the
last slot. A store that cannot answer raises `StoreUnavailable` with a reason; the middleware then falls back to its
own in-memory store.

The SQLite file is disposable: one that is corrupt, at open or later, is moved aside and recreated, and one that was
deleted or replaced under a running worker is reopened, so workers never keep counting in different files. Opening
holds a file lock (`<path>.lock`), so workers that find the same bad file recover it once.
"""

import contextlib
import datetime
import logging
import os
import sqlite3
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Protocol, Tuple

import filelock

logger = logging.getLogger(__name__)

SCHEMA = (
    "CREATE TABLE IF NOT EXISTS hits (key TEXT NOT NULL, ts REAL NOT NULL)",
    "CREATE INDEX IF NOT EXISTS hits_key_ts ON hits (key, ts)",
    "CREATE INDEX IF NOT EXISTS hits_ts ON hits (ts)",
)


@dataclass(frozen=True)
class Decision:
    allowed: bool
    count: int  # the key's recorded requests in the window, after this check
    oldest: Optional[float]  # the oldest of them (the window frees a slot at oldest + window)


class RateLimitStore(Protocol):
    """What the middleware needs of a store: InMemoryStore, SQLiteStore, or app.rate_limit_redis."""

    def hit(self, key: str, limit: int, now: float, window: float) -> Decision:
        """Check and record one request, atomically; raises StoreUnavailable when the store cannot answer."""


class StoreUnavailable(Exception):
    def __init__(self, reason: str, detail: str = "") -> None:
        super().__init__(f"rate-limit store unavailable ({reason}): {detail}")
        self.reason = reason


def classify_error(error: BaseException) -> str:
    """A short reason for a SQLite error: locked, readonly, full, unavailable, corrupt or error."""
    message = str(error).lower()
    if "locked" in message or "busy" in message:
        return "locked"
    if "readonly" in message or "read-only" in message:
        return "readonly"
    if "full" in message:
        return "full"
    if "unable to open" in message:
        return "unavailable"
    if "malformed" in message or "not a database" in message:
        return "corrupt"
    return "error"


def _seam(point: str) -> None:
    """Called between the statements of a check; the crash and fault tests replace it."""


class InMemoryStore:
    """One process's sliding log (the behaviour before D1); bounded by evicting stale clients when large."""

    def __init__(self, max_tracked: int = 10_000) -> None:
        self.max_tracked = max_tracked
        self._history: Dict[str, List[float]] = {}
        self._lock = threading.Lock()

    def _evict_stale(self, cutoff: float) -> None:
        """Drop clients with no request inside the window; the caller holds the lock."""
        for key in [k for k, ts in self._history.items() if not ts or ts[-1] <= cutoff]:
            del self._history[key]

    def hit(self, key: str, limit: int, now: float, window: float) -> Decision:
        cutoff = now - window
        with self._lock:
            if len(self._history) >= self.max_tracked:
                self._evict_stale(cutoff)
            valid = [t for t in self._history.get(key, []) if t > cutoff]
            allowed = len(valid) < limit
            if allowed:
                valid.append(now)
            self._history[key] = valid
            return Decision(allowed, len(valid), min(valid) if valid else None)

    def sweep(self, now: float, window: float) -> None:
        with self._lock:
            self._evict_stale(now - window)
            for key, ts in self._history.items():
                self._history[key] = [t for t in ts if t > now - window]

    def size(self) -> int:
        with self._lock:
            return sum(len(ts) for ts in self._history.values())


class SQLiteStore:
    """A sliding log in one SQLite file shared by the processes of one machine (local disk only, not NFS)."""

    def __init__(self, path: Path, busy_timeout: float = 0.25, sweep_every: int = 1000) -> None:
        self.path = Path(path)
        self.busy_timeout = busy_timeout
        self.sweep_every = sweep_every
        self.recreated = 0
        self._checks = 0
        self._lock = threading.Lock()
        self._identity: Optional[Tuple[int, int]] = None
        self._conn: Optional[sqlite3.Connection] = self._open()

    def _file_identity(self) -> Optional[Tuple[int, int]]:
        try:
            found = os.stat(self.path)
        except OSError:
            return None
        return found.st_dev, found.st_ino

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=self.busy_timeout, isolation_level=None, check_same_thread=False)
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            for statement in SCHEMA:
                conn.execute(statement)
            (status,) = conn.execute("PRAGMA quick_check").fetchone()
            if status != "ok":
                raise sqlite3.DatabaseError(f"quick_check: {status}")
        except BaseException:
            conn.close()  # Windows cannot rename a file that is still open
            raise
        return conn

    def _open(self) -> sqlite3.Connection:
        """Open the file, one process at a time; whatever goes wrong is a StoreUnavailable, never another error."""
        try:
            with filelock.FileLock(f"{self.path}.lock", timeout=max(1.0, self.busy_timeout)):
                try:
                    conn = self._connect()
                except sqlite3.OperationalError:
                    raise
                except sqlite3.DatabaseError as error:  # not a database, or corrupt: state is ephemeral, start again
                    self._move_aside(error)
                    conn = self._connect()
                self._identity = self._file_identity()
                return conn
        except filelock.Timeout as error:
            raise StoreUnavailable("locked", str(error)) from error
        except sqlite3.Error as error:
            raise StoreUnavailable(classify_error(error), str(error)) from error
        except OSError as error:  # the directory or the bad file cannot be written (Windows: open elsewhere)
            raise StoreUnavailable("unavailable", str(error)) from error

    def _move_aside(self, error: sqlite3.DatabaseError) -> None:
        stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        aside = self.path.with_name(f"{self.path.name}.corrupt-{stamp}")
        os.replace(self.path, aside)
        for suffix in ("-wal", "-shm"):
            Path(f"{self.path}{suffix}").unlink(missing_ok=True)
        self.recreated += 1
        logger.error("Rate-limit store %s was unreadable (%s): moved to %s and recreated", self.path, error, aside)

    def _connection(self) -> sqlite3.Connection:
        """The open connection; reopened after corruption, or if the file was deleted or replaced (caller holds the
        lock)."""
        if self._conn is not None and self._file_identity() != self._identity:
            self._disconnect()
        if self._conn is None:
            self._conn = self._open()
        return self._conn

    def _disconnect(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def hit(self, key: str, limit: int, now: float, window: float) -> Decision:
        with self._lock:
            conn = self._connection()
            try:
                conn.execute("BEGIN IMMEDIATE")
                try:
                    conn.execute("DELETE FROM hits WHERE key = ? AND ts <= ?", (key, now - window))
                    count, oldest = conn.execute("SELECT COUNT(*), MIN(ts) FROM hits WHERE key = ?", (key,)).fetchone()
                    allowed = count < limit
                    _seam("before_insert")
                    if allowed:
                        conn.execute("INSERT INTO hits (key, ts) VALUES (?, ?)", (key, now))
                        count, oldest = count + 1, now if oldest is None else min(oldest, now)
                    _seam("before_commit")
                    conn.execute("COMMIT")
                except BaseException:
                    if conn.in_transaction:
                        with contextlib.suppress(sqlite3.Error):  # report the first error, not the rollback's
                            conn.execute("ROLLBACK")
                    raise
            except sqlite3.Error as error:
                reason = classify_error(error)
                if reason == "corrupt":
                    self._disconnect()  # the next check opens the file again, which recreates it
                raise StoreUnavailable(reason, str(error)) from error
            self._checks += 1
        if self.sweep_every and self._checks % self.sweep_every == 0:
            with contextlib.suppress(StoreUnavailable):  # this check is decided; a later sweep catches up
                self.sweep(now, window)
        return Decision(allowed, count, oldest)

    def sweep(self, now: float, window: float) -> None:
        """Delete every expired row (all keys); keeps the file bounded by (keys in the window) x limit rows."""
        with self._lock:
            try:
                self._connection().execute("DELETE FROM hits WHERE ts <= ?", (now - window,))
            except sqlite3.Error as error:
                raise StoreUnavailable(classify_error(error), str(error)) from error

    def size(self) -> int:
        with self._lock:
            (rows,) = self._connection().execute("SELECT COUNT(*) FROM hits").fetchone()
            return int(rows)

    def close(self) -> None:
        with self._lock:
            self._disconnect()

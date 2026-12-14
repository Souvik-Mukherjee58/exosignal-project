"""The rate limiter with a shared store (docs/design/d1-rate-limiting.md): workers share one limit, a failing store
falls back to the worker's own limit without a 5xx, the store file's default path and its override, and a check
blocked on the store's lock does not stall other requests on the worker's event loop.

SYNTHETIC TEST DATA: client addresses are from documentation ranges (RFC 5737); paths are temporary.
"""

import os
import socket
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import List

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.rate_limit_middleware import RateLimitingMiddleware, default_store_path, sqlite_store_factory
from app.rate_limit_store import Decision, SQLiteStore, StoreUnavailable

BACKEND = Path(__file__).resolve().parents[1]


def _app(limit: int, store_factory=None) -> TestClient:
    mini = FastAPI()
    mini.add_middleware(RateLimitingMiddleware, requests_per_minute=limit, store_factory=store_factory)

    @mini.get("/x")
    def x():
        return {"ok": True}

    @mini.get("/health")
    def health():
        return {"ok": True}

    return TestClient(mini)


def test_two_workers_sharing_one_store_allow_exactly_the_limit(tmp_path: Path) -> None:
    factory = sqlite_store_factory(tmp_path / "shared.sqlite3", busy_timeout=1.0)
    worker_a, worker_b = _app(5, factory), _app(5, factory)
    codes = [(worker_a if i % 2 else worker_b).get("/x").status_code for i in range(12)]
    assert codes.count(200) == 5 and codes.count(429) == 7


def test_with_the_memory_store_each_worker_counts_alone() -> None:
    worker_a, worker_b = _app(5), _app(5)
    codes = [(worker_a if i % 2 else worker_b).get("/x").status_code for i in range(12)]
    assert codes.count(200) == 10  # the behaviour before D1: N workers allow N x the limit


class _FailingStore:
    def __init__(self, reason: str) -> None:
        self.reason = reason

    def hit(self, key: str, limit: int, now: float, window: float) -> Decision:
        raise StoreUnavailable(self.reason, "SYNTHETIC failure")


@pytest.mark.parametrize("reason", ["locked", "readonly", "full", "error"])
def test_a_failing_store_falls_back_to_the_local_limit_without_a_5xx(reason: str, caplog) -> None:
    client = _app(3, lambda port: _FailingStore(reason))
    with caplog.at_level("WARNING", logger="app.rate_limit_middleware"):
        codes = [client.get("/x").status_code for _ in range(5)]
    assert codes == [200, 200, 200, 429, 429]
    limiter = _middleware(client)
    assert limiter.counters["store_errors"] == {reason: 5}
    assert limiter.counters["fallback_checks"] == 5
    assert sum(1 for r in caplog.records if reason in r.getMessage()) == 1  # logged once, not per request


def test_a_store_that_cannot_open_falls_back_and_is_retried(tmp_path: Path) -> None:
    blocker = tmp_path / "not-a-directory"
    blocker.write_text("SYNTHETIC TEST DATA")
    client = _app(2, sqlite_store_factory(blocker / "ratelimit.sqlite3", busy_timeout=0.1))
    assert [client.get("/x").status_code for _ in range(3)] == [200, 200, 429]
    assert _middleware(client).counters["store_errors"] == {"unavailable": 3}


def _middleware(client: TestClient) -> RateLimitingMiddleware:
    client.get("/health")  # builds the middleware stack
    stack = client.app.middleware_stack
    while stack is not None and not isinstance(stack, RateLimitingMiddleware):
        stack = getattr(stack, "app", None)
    assert isinstance(stack, RateLimitingMiddleware)
    return stack


def test_the_default_store_path_is_in_the_temp_directory_and_names_the_port() -> None:
    assert default_store_path(8000) == Path(tempfile.gettempdir()) / "exosignal-ratelimit-8000.sqlite3"
    assert default_store_path(8001) != default_store_path(8000)


def test_the_factory_uses_the_default_path_for_the_request_port(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    client = _app(5, sqlite_store_factory(None, busy_timeout=1.0))
    assert client.get("/x").status_code == 200  # TestClient requests arrive on port 80 of "testserver"
    store = SQLiteStore(tmp_path / "exosignal-ratelimit-80.sqlite3")
    assert store.size() == 1
    store.close()


def test_the_configured_path_overrides_the_default(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "unused"))
    chosen = tmp_path / "chosen.sqlite3"
    client = _app(5, sqlite_store_factory(chosen, busy_timeout=1.0))
    assert client.get("/x").status_code == 200
    store = SQLiteStore(chosen)
    assert store.size() == 1
    store.close()
    assert not (tmp_path / "unused").exists()


# ── the event loop is not stalled by a blocked check (a real uvicorn worker) ────────────────────────────────


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _get(url: str) -> int:
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"Connection": "close"}), timeout=30) as r:
            return r.status
    except urllib.error.HTTPError as error:
        return error.code


def test_a_blocked_check_does_not_stall_other_requests(tmp_path: Path) -> None:
    db = tmp_path / "ratelimit.sqlite3"
    port = _free_port()
    env = dict(
        os.environ,
        PYTHONIOENCODING="utf-8",
        RATE_LIMIT_STORE="sqlite",
        RATE_LIMIT_STORE_PATH=str(db),
        RATE_LIMIT_STORE_BUSY_TIMEOUT="2.0",
    )
    server = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port), "--workers", "1"],
        cwd=BACKEND,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    base = f"http://127.0.0.1:{port}"
    try:
        deadline = time.time() + 120
        while time.time() < deadline:
            try:
                if _get(base + "/ready") == 200:
                    break
            except OSError:
                time.sleep(0.25)
        assert _get(base + "/") == 200  # opens the store
        check = SQLiteStore(db)
        assert check.size() == 1  # the app counts in the shared file (RATE_LIMIT_STORE=sqlite reached app.main)
        check.close()
        holder = sqlite3.connect(db, isolation_level=None)
        holder.execute("BEGIN IMMEDIATE")  # another process holds the write lock
        blocked = [threading.Thread(target=_get, args=(base + "/",)) for _ in range(4)]
        for t in blocked:
            t.start()
        time.sleep(0.2)  # the checks are now waiting for the lock
        latencies: List[float] = []

        def probe() -> None:
            started = time.perf_counter()
            assert _get(base + "/health") == 200
            latencies.append(time.perf_counter() - started)

        # 20 probes, 0.1 s apart, while the lock is held: each one measures how long the loop kept it waiting.
        probes = []
        for _ in range(20):
            probes.append(threading.Thread(target=probe))
            probes[-1].start()
            time.sleep(0.1)
        for t in probes:
            t.join(timeout=60)
        holder.execute("ROLLBACK")
        holder.close()
        for t in blocked:
            t.join(timeout=30)
    finally:
        if os.name == "nt":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(server.pid)], capture_output=True)
        else:
            server.terminate()
        server.wait(timeout=30)
    p95 = sorted(latencies)[18]
    # Measured (Windows, 5 runs each): with hit() on the loop the probes' p95 was 8.80-8.89 s (each waited for the
    # blocked checks, about 2.0 s apiece); off the loop it was 0.027-0.029 s. 0.5 s is about 17x the measured p95
    # and a quarter of the 2.0 s busy timeout that a stalled loop waits per check.
    assert p95 < STALL_P95_SECONDS, (p95, statistics.median(latencies))


STALL_P95_SECONDS = 0.5

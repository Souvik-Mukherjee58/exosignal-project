"""A real `uvicorn app.main:app` for tests and for scripts/measure_rate_limit.py: real worker processes, a free port,
its own temporary directory, its output in a log file, and connections pinned to a known worker.
"""

import contextlib
import http.client
import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Sequence, Tuple

BACKEND = Path(__file__).resolve().parents[1]


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def get_status(url: str, timeout: float = 30.0) -> int:
    """The status of one GET on a new connection."""
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"Connection": "close"}), timeout=timeout) as r:
            r.read()
            return int(r.status)
    except urllib.error.HTTPError as error:
        return error.code


class WorkerConnection:
    """A keep-alive connection: every request on it is answered by the same worker process, `pid`."""

    def __init__(self, port: int) -> None:
        self._conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
        self.pid = int(self.metrics()["worker_pid"])

    def _get(self, path: str, headers: Dict[str, str]) -> Tuple[int, bytes]:
        self._conn.request("GET", path, headers=headers)
        response = self._conn.getresponse()
        return response.status, response.read()

    def metrics(self) -> Dict[str, Any]:
        """The rate limiter's counters of this connection's worker."""
        return dict(json.loads(self._get("/metrics", {})[1])["subsystems"]["rate_limit"])

    def statuses(self, client: str, requests: int, path: str = "/") -> List[int]:
        """`requests` GETs, one after another, by the client address `client` (the server trusts one proxy hop)."""
        return [self._get(path, {"X-Forwarded-For": client})[0] for _ in range(requests)]

    def is_open(self) -> bool:
        try:
            return int(self.metrics()["worker_pid"]) == self.pid
        except (OSError, http.client.HTTPException):
            return False

    def close(self) -> None:
        self._conn.close()


def _try_connect(port: int) -> Optional[WorkerConnection]:
    try:
        return WorkerConnection(port)
    except (OSError, http.client.HTTPException):
        return None


@contextlib.contextmanager
def one_connection_per_worker(port: int, workers: int) -> Iterator[List[WorkerConnection]]:
    """One open connection to each of the `workers` processes.

    Which worker accepts a new connection is up to the kernel, and one worker can take dozens in a row, so a burst of
    new connections does not prove that two workers took part. Connecting several times at once reaches the others.
    """
    found: Dict[int, WorkerConnection] = {}
    deadline = time.monotonic() + 60
    try:
        with ThreadPoolExecutor(8) as pool:
            while len(found) < workers:
                if time.monotonic() > deadline:
                    raise RuntimeError(f"only {len(found)} of {workers} workers answered")
                for connection in pool.map(lambda _: _try_connect(port), range(8)):
                    if connection is not None and found.setdefault(connection.pid, connection) is not connection:
                        connection.close()
                # the server closes a connection that was idle too long, which one can be after a slow round
                for pid in [pid for pid, connection in found.items() if not connection.is_open()]:
                    found.pop(pid).close()
        yield list(found.values())
    finally:
        for connection in found.values():
            connection.close()


def at_once(connections: Sequence[WorkerConnection], client: str, requests: int) -> List[int]:
    """Statuses of `requests` GETs by one client on every connection, all connections at the same time."""
    with ThreadPoolExecutor(len(connections)) as pool:
        return [code for codes in pool.map(lambda c: c.statuses(client, requests), connections) for code in codes]


@dataclass
class LiveServer:
    base: str
    port: int
    tmp: Path
    log: Path
    process: "subprocess.Popen[bytes]"


def stop(process: "subprocess.Popen[bytes]") -> None:
    if os.name == "nt":  # uvicorn's workers are children: stop the whole tree
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], capture_output=True)
    else:
        process.terminate()
    try:
        process.wait(timeout=30)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=30)


@contextlib.contextmanager
def live_server(tmp: Path, workers: int, **env: str) -> Iterator[LiveServer]:
    """Start the app with `workers` processes and yield once every worker has finished its startup.

    The RATE_LIMIT_* variables of the calling process are not inherited: a test sees the defaults unless it sets them.
    """
    tmp.mkdir(parents=True, exist_ok=True)
    port, log = free_port(), tmp / "server.log"
    child_env = {k: v for k, v in os.environ.items() if not k.startswith("RATE_LIMIT_")}
    child_env.update(PYTHONIOENCODING="utf-8", TRUSTED_PROXY_HOPS="1", TMPDIR=str(tmp), TEMP=str(tmp), TMP=str(tmp))
    child_env.update(env)
    command = [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port)]
    command += ["--timeout-keep-alive", "60"]  # the default 5 s closes connections while other servers still start
    with log.open("wb") as out:
        process = subprocess.Popen(
            [*command, "--workers", str(workers)], cwd=BACKEND, env=child_env, stdout=out, stderr=subprocess.STDOUT
        )
    try:
        deadline = time.monotonic() + 120
        while log.read_bytes().count(b"Application startup complete") < workers:
            if process.poll() is not None or time.monotonic() > deadline:
                raise RuntimeError(f"the server did not start: {log.read_text('utf-8', 'replace')[-2000:]}")
            time.sleep(0.05)
        base = f"http://127.0.0.1:{port}"
        while get_status(base + "/ready") != 200:
            if time.monotonic() > deadline:
                raise RuntimeError("the server did not become ready")
            time.sleep(0.05)
        yield LiveServer(base, port, tmp, log, process)
    finally:
        stop(process)


def limit_env(limit: int) -> Dict[str, str]:
    """Settings the live rate-limit tests share: a small limit, and a lock wait long enough for a loaded CI runner
    (a check that times out falls back to the worker's own count, which is the documented tolerance)."""
    return {"RATE_LIMIT_PER_MINUTE": str(limit), "RATE_LIMIT_STORE_BUSY_TIMEOUT": "10"}

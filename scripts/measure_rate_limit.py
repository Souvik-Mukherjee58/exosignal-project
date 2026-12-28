"""Measure the rate limiter with real uvicorn workers: how many requests one client gets, and what a check costs.

Usage (from the repository root, with the backend's Python; the machine should be otherwise idle):
    python scripts/measure_rate_limit.py --out rate-limit.json [--stores memory sqlite redis] [--workers 1 2]
        [--machines 1 2] [--repeats 5]

A "machine" is a server with its own temporary directory, so its own SQLite file; the machines of a redis configuration
share one real Redis (tests/redis_server.py starts it with Docker).
Every configuration has its own servers, all started first; the repeats then go round the configurations, one at a
time, so a slow minute on the machine is spread over all of them. In each repeat:
- allowance: one new client address sends 2 x the limit on one keep-alive connection per worker of every machine, all
  connections at once; the 200s are counted (the limit is 120 per minute, and a repeat must finish inside the 60 s window);
- latency: GET / on one connection to every worker of the first machine, one request at a time, with a new client address every 100 requests so that
  nothing is rejected; p50 and p95 in ms, client side.
SYNTHETIC: client addresses are from the benchmarking range 198.18.0.0/15 (RFC 2544).
"""

import argparse
import contextlib
import datetime
import json
import os
import platform
import statistics
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from tests.live_server import at_once, live_server, one_connection_per_worker  # noqa: E402
from tests.redis_server import redis_server  # noqa: E402

LIMIT = 120
WINDOW_SECONDS = 60
PER_CLIENT = 100
_clients = 0


def new_client() -> str:
    global _clients
    _clients += 1
    return f"198.18.{_clients // 250}.{_clients % 250 + 1}"


def allowance(ports: List[int], workers: int) -> Dict[str, Any]:
    with contextlib.ExitStack() as opened:
        connections = [c for port in ports for c in opened.enter_context(one_connection_per_worker(port, workers))]
        started = time.perf_counter()
        codes = at_once(connections, new_client(), 2 * LIMIT)
        seconds = time.perf_counter() - started
        counters = [c.metrics() for c in connections]
        fallbacks = sum(m["fallback_checks"] + m.get("redis", {}).get("fallback_checks", 0) for m in counters)
    if seconds >= WINDOW_SECONDS:
        raise SystemExit(f"invalid repeat: {seconds:.0f} s is longer than the window")
    return {"sent": len(codes), "allowed": codes.count(200), "rejected": codes.count(429), "fallbacks_total": fallbacks}


def latency(port: int, workers: int, requests: int) -> Dict[str, float]:
    samples: List[float] = []
    with one_connection_per_worker(port, workers) as connections:
        for connection in connections:
            for _ in range(requests // workers // PER_CLIENT):
                client = new_client()
                for _ in range(PER_CLIENT):
                    started = time.perf_counter()
                    (code,) = connection.statuses(client, 1)
                    samples.append((time.perf_counter() - started) * 1000)
                    if code != 200:
                        raise SystemExit(f"latency request answered {code}")
    samples.sort()
    return {"n": len(samples), "p50_ms": statistics.median(samples), "p95_ms": samples[int(0.95 * len(samples))]}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--stores", nargs="+", default=["memory", "sqlite"])
    parser.add_argument("--workers", nargs="+", type=int, default=[1, 2])
    parser.add_argument("--machines", nargs="+", type=int, default=[1])
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--requests", type=int, default=1000, help="latency requests per configuration and repeat")
    args = parser.parse_args()
    configs = [(store, w, m) for m in args.machines for w in args.workers for store in args.stores]
    runs: List[Dict[str, Any]] = []
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        ports: Dict[Any, List[int]] = {}
        with contextlib.ExitStack() as servers:
            redis_url = servers.enter_context(redis_server()).url if "redis" in args.stores else ""
            for store, workers, machines in configs:
                env = {"RATE_LIMIT_PER_MINUTE": str(LIMIT), "RATE_LIMIT_STORE": store, "REDIS_URL": redis_url}
                ports[store, workers, machines] = [
                    servers.enter_context(
                        live_server(Path(tmp) / f"{store}-{workers}-{machines}-{i}", workers, **env)
                    ).port
                    for i in range(machines)
                ]
            for repeat in range(1, args.repeats + 1):
                for store, workers, machines in configs:
                    used = ports[store, workers, machines]
                    row = {"store": store, "workers": workers, "machines": machines, "repeat": repeat}
                    runs.append({**row, **allowance(used, workers), **latency(used[0], workers, args.requests)})
    machine = {"platform": platform.platform(), "cpus": os.cpu_count(), "python": platform.python_version()}
    date = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    args.out.write_text(json.dumps({"date": date, "limit": LIMIT, "machine": machine, "runs": runs}, indent=2) + "\n")
    print(
        "| store | machines | workers each | allowed (limit 120), per repeat | p50 ms, min-max of repeats | p95 ms, min-max of repeats |"
    )
    print("| --- | --- | --- | --- | --- | --- |")
    for store, workers, machines in configs:
        rows = [r for r in runs if (r["store"], r["workers"], r["machines"]) == (store, workers, machines)]
        spread = [f"{min(r[k] for r in rows):.2f}-{max(r[k] for r in rows):.2f}" for k in ("p50_ms", "p95_ms")]
        allowed = ", ".join(str(r["allowed"]) for r in rows)
        print(f"| {store} | {machines} | {workers} | {allowed} | {spread[0]} | {spread[1]} |")


if __name__ == "__main__":
    main()

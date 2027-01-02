"""Verify the rate limit on two backends behind a load balancer (docs/design/two-machines.md). Local containers, not a cloud.

    python scripts/verify_two_machines.py [--repeats 20] [--stacks 4] [--out two-machines.json]

Needs Docker and only the standard library. It builds the backend image, starts deploy/two-machines/compose.yml, sends
every request through nginx, and removes the containers afterwards. The Redis repeats are shared out over `--stacks`
independent copies of the containers that run at the same time. Exit code 0 only if every check of every repeat holds.

With RATE_LIMIT_STORE=sqlite, each repeat: one client gets twice the limit (the problem).
With RATE_LIMIT_STORE=redis, each repeat:
1. shared: both machines answer, and one client gets exactly the limit;
2. outage: Redis is killed while requests run. No 5xx; each machine then allows the limit by itself and reports the
   fallback in its metrics and its log;
3. recovery: Redis is started again and one client gets exactly the limit;
4. one backend is killed while requests run. No 5xx, at most one answer per connection is cut short, no client gets more than the limit, and the other backend keeps the
   limit alone, counted once nginx has stopped trying the killed one; the backend is then started again.

A failed check prints every answer it rejects (status, headers, body) and the last errors nginx logged.

SYNTHETIC: client addresses are from the benchmarking range 198.18.0.0/15 (RFC 2544), a new one per check.
"""

import argparse
import contextlib
import datetime
import http.client
import itertools
import json
import os
import platform
import subprocess
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, NamedTuple, Set, Tuple

COMPOSE = Path(__file__).resolve().parents[1] / "deploy" / "two-machines" / "compose.yml"
MACHINES = {"machine-1": "backend-1", "machine-2": "backend-2"}
KILLED = "machine-2"
WORKERS = 2 * len(MACHINES)
LIMIT = 30
WINDOW = 60  # seconds over which a backend counts
CONNECTIONS, PER_CONNECTION = 8, 15  # 120 requests: 60 for each machine, twice the limit
SETTLED = 20  # answers in a row without a try at the killed backend; nginx takes turns, so 2 would do
_numbers = itertools.count(1)


class Answer(NamedTuple):
    status: int
    machine: str
    body: bytes
    cut: bool = False  # the connection closed before the whole body arrived
    headers: Tuple[Tuple[str, str], ...] = ()


def new_client() -> str:
    number = next(_numbers)
    return f"198.18.{number // 250}.{number % 250 + 1}"


def check(ok: bool, what: str, seen: Any) -> None:
    if not ok:
        raise SystemExit(f"FAILED: {what}; seen: {seen}")


def check_each(ok: Callable[[Answer], bool], what: str, answers: List[Answer]) -> None:
    """Fail if `ok` is false for any answer, after printing each of those answers."""
    rejected = [answer for answer in answers if not ok(answer)]
    for a in rejected:
        print(f"REJECTED ({what}): status {a.status}, cut short: {a.cut}", flush=True)
        print(f"  headers: {dict(a.headers)}\n  X-Machine-ID: {a.machine or '(none)'}\n  body: {a.body!r}", flush=True)
    check(not rejected, what, f"{len(rejected)} of {len(answers)} answers rejected, printed above")


class Stack:
    """The running containers, reached through nginx."""

    def __init__(self, project: str, store: str) -> None:
        self._base = ["docker", "compose", "-p", project, "-f", str(COMPOSE)]
        self._env = {**os.environ, "RATE_LIMIT_STORE": store, "RATE_LIMIT_PER_MINUTE": str(LIMIT)}
        self.port = 0

    def compose(self, *args: str) -> str:
        done = subprocess.run(
            [*self._base, *args], env=self._env, capture_output=True, text=True, encoding="utf-8", errors="replace"
        )
        if done.returncode != 0:
            raise RuntimeError(f"docker compose {args[0]} failed: {done.stderr[-2000:]}")
        return done.stdout

    def get(self, connection: http.client.HTTPConnection, path: str, client: str) -> Answer:
        connection.request("GET", path, headers={"X-Forwarded-For": client})
        response = connection.getresponse()
        machine = response.headers.get("X-Machine-ID", "")
        headers = tuple(response.headers.items())
        try:
            return Answer(response.status, machine, response.read(), headers=headers)
        except http.client.IncompleteRead as error:
            connection.close()  # the next request opens a new one
            return Answer(response.status, machine, error.partial, cut=True, headers=headers)

    def _connection(self) -> http.client.HTTPConnection:
        return http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)

    def burst(self, client: str, requests: int = PER_CONNECTION) -> List[Answer]:
        """`requests` GETs by one client on each of the connections, all at the same time."""

        def one(_: int) -> List[Answer]:
            with contextlib.closing(self._connection()) as connection:
                return [self.get(connection, "/", client) for _ in range(requests)]

        started = time.monotonic()
        with ThreadPoolExecutor(CONNECTIONS) as pool:
            burst = [answer for answers in pool.map(one, range(CONNECTIONS)) for answer in answers]
        took = round(time.monotonic() - started, 1)
        check(took < WINDOW, "a burst fits in the window, or its first requests no longer count", f"{took} s")
        return burst

    def during(self, action: Callable[[], Any]) -> List[List[Answer]]:
        """The answers from 0.1 s before `action` until 0.5 s after it, one list per client.

        A new client starts after every 120 requests, so some client is always spending its limit when things break.
        """
        answers: Dict[str, List[Answer]] = {}
        clients = [new_client() for _ in range(500)]
        turn = itertools.count()
        done = threading.Event()

        def ask() -> None:
            with contextlib.closing(self._connection()) as connection:
                while not done.is_set():
                    client = clients[next(turn) // (CONNECTIONS * PER_CONNECTION)]
                    answers.setdefault(client, []).append(self.get(connection, "/", client))

        with ThreadPoolExecutor(CONNECTIONS) as pool:
            asking = [pool.submit(ask) for _ in range(CONNECTIONS)]
            try:
                time.sleep(0.1)
                action()
                time.sleep(0.5)
            finally:
                done.set()
            for future in asking:
                future.result()
        return list(answers.values())

    def workers(self) -> Dict[Tuple[str, int], Dict[str, Any]]:
        """The rate-limit metrics of every worker process that answered 40 requests for /metrics."""
        found = {}
        for _ in range(40):
            with contextlib.closing(self._connection()) as connection:
                answer = self.get(connection, "/metrics", new_client())
            if answer.status == 200:
                metrics = json.loads(answer.body)["subsystems"]["rate_limit"]
                found[answer.machine, int(metrics["worker_pid"])] = metrics
        return found

    def wait_until_shared(self) -> float:
        """Seconds until all four workers answer and count in Redis. A worker tries Redis again when a request comes."""
        started = time.monotonic()
        while True:
            self.burst(new_client(), 2)
            workers = self.workers()
            shared = [w for w in workers.values() if w.get("redis", {}).get("available") == 1]
            if len(workers) == len(shared) == WORKERS:
                return time.monotonic() - started
            check(time.monotonic() - started < 60, "all workers count in Redis within 60 s", workers)

    def wait_until_dropped(self) -> float:
        """Seconds until nginx has stopped trying the killed backend: SETTLED answers in a row after one try each.

        nginx keeps the address until DNS says that it is gone, and until then every second request tries it first.
        X-Upstream-Addr (nginx.conf) lists the addresses that were tried.
        """
        started = time.monotonic()
        in_a_row = 0
        with contextlib.closing(self._connection()) as connection:
            while in_a_row < SETTLED:
                answer = self.get(connection, "/", new_client())
                check_each(lambda a: a.status == 200, "one backend stopped: every answer is 200", [answer])
                tried = dict(answer.headers).get("X-Upstream-Addr", "")
                check(tried != "", "nginx names the addresses it tried", answer)
                in_a_row = in_a_row + 1 if len(tried.split()) == 1 else 0
                check(time.monotonic() - started < 60, "nginx drops the killed backend within 60 s", tried)
        return time.monotonic() - started

    def nginx_errors(self) -> str:
        """The last errors that nginx logged."""
        done = subprocess.run(
            [*self._base, "logs", "--no-log-prefix", "nginx"],
            env=self._env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        return "\n".join([line for line in done.stdout.splitlines() if "[error]" in line][-20:])

    def events(self, event: str) -> Dict[str, int]:
        """How often each machine has logged the event."""
        return {
            machine: self.compose("logs", "--no-log-prefix", service).count(f'"event": "{event}"')
            for machine, service in MACHINES.items()
        }


@contextlib.contextmanager
def stack(store: str) -> Iterator[Stack]:
    running = Stack(f"exosignal-2m-{uuid.uuid4().hex[:8]}", store)
    try:
        running.compose("up", "-d", "--wait", "--wait-timeout", "120")
        running.port = int(running.compose("port", "nginx", "80").strip().rsplit(":", 1)[1])
        yield running
    except SystemExit:
        print(f"Last errors of nginx ({store}):\n{running.nginx_errors()}", flush=True)
        raise
    finally:
        running.compose("down", "-v", "--timeout", "1")


def allowed(answers: List[Answer]) -> int:
    check_each(lambda a: a.status in (200, 429), "every answer is 200 or 429", answers)
    check_each(lambda a: not a.cut or a.machine == KILLED, "only a killed backend cuts an answer short", answers)
    return sum(answer.status == 200 for answer in answers)


def cut(answers: List[Answer]) -> int:
    return sum(answer.cut for answer in answers)


def machines(answers: List[Answer]) -> Set[str]:
    return {answer.machine for answer in answers}


def sqlite_repeat(two: Stack) -> Dict[str, Any]:
    answers = two.burst(new_client())
    check(machines(answers) == set(MACHINES), "both machines answer", machines(answers))
    check(allowed(answers) == 2 * LIMIT, "without a shared store, twice the limit", allowed(answers))
    return {"allowed": allowed(answers)}


def shared_limit(two: Stack, what: str, expected: Set[str]) -> int:
    answers = two.burst(new_client())
    check_each(lambda a: a.machine in expected, f"{what}: answers come from {sorted(expected)}", answers)
    check(machines(answers) == expected, f"{what}: answers come from {sorted(expected)}", machines(answers))
    check(allowed(answers) == LIMIT, f"{what}: exactly the limit", allowed(answers))
    return allowed(answers)


def redis_repeat(two: Stack) -> Dict[str, Any]:
    both = set(MACHINES)
    row: Dict[str, Any] = {"shared": shared_limit(two, "shared", both)}

    logged = two.events("rate_limit_redis_down")
    clients = two.during(lambda: two.compose("kill", "redis"))
    check(sum(map(cut, clients)) == 0, "Redis killed: no answer is cut short", sum(map(cut, clients)))
    row["during_outage"], row["during_outage_clients"] = max(map(allowed, clients)), len(clients)
    # A client can spend the limit in Redis and then once more on each machine.
    check(row["during_outage"] <= 3 * LIMIT, "Redis killed mid-run: at most 3 x the limit", row["during_outage"])
    answers = two.burst(new_client())
    row["outage"] = allowed(answers)
    check(row["outage"] == 2 * LIMIT, "Redis down: the limit on each machine", row["outage"])
    down = {machine for (machine, _), w in two.workers().items() if w["redis"]["available"] == 0}
    check(down == both, "each machine reports the fallback in its metrics", down)
    now = two.events("rate_limit_redis_down")
    check(all(now[m] > logged[m] for m in MACHINES), "each machine logs rate_limit_redis_down", (logged, now))

    two.compose("start", "redis")
    row["recovery_seconds"] = round(two.wait_until_shared(), 2)
    row["recovered"] = shared_limit(two, "Redis back", both)

    clients = two.during(lambda: two.compose("kill", MACHINES[KILLED]))
    row["during_kill"], row["during_kill_clients"] = max(map(allowed, clients)), len(clients)
    # nginx had already passed on the headers of these answers, so it could not ask the other backend instead.
    row["cut_by_kill"] = sum(map(cut, clients))
    check(row["cut_by_kill"] <= CONNECTIONS, "at most one answer per connection is cut short", row["cut_by_kill"])
    check(row["during_kill"] <= LIMIT, "backend killed mid-run: at most the limit", row["during_kill"])
    row["drop_seconds"] = round(two.wait_until_dropped(), 2)
    row["one_backend"] = shared_limit(two, "one backend left", {"machine-1"})
    two.compose("up", "-d", "--wait", MACHINES[KILLED])
    two.wait_until_shared()
    return row


def run(store: str, repeats: int) -> List[Dict[str, Any]]:
    """`repeats` repeats, one after another, on containers of their own."""
    rows = []
    with stack(store) as two:
        if store == "redis":
            two.wait_until_shared()
        for number in range(1, repeats + 1):
            rows.append(sqlite_repeat(two) if store == "sqlite" else redis_repeat(two))
            print(f"{store} {number}/{repeats}: {rows[-1]}", flush=True)
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--repeats", type=int, default=20)
    parser.add_argument("--stacks", type=int, default=4)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    Stack("exosignal-2m-build", "redis").compose("build", "backend-1")
    shares = [args.repeats // args.stacks + (i < args.repeats % args.stacks) for i in range(args.stacks)]
    with ThreadPoolExecutor(1 + args.stacks) as pool:
        sqlite = pool.submit(run, "sqlite", args.repeats)
        redis = [pool.submit(run, "redis", share) for share in shares if share]
        results = {"sqlite": sqlite.result(), "redis": [row for part in redis for row in part.result()]}
    report = {
        "date": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
        "environment": "local containers, not a cloud deployment",
        "machine": {"platform": platform.platform(), "cpus": os.cpu_count()},
        "limit": LIMIT,
        "requests_per_burst": CONNECTIONS * PER_CONNECTION,
        "repeats": args.repeats,
        "stacks_at_once": args.stacks,
        "results": results,
    }
    if args.out:
        args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"\n| Measured (limit {LIMIT}) | Lowest | Highest |\n| --- | --- | --- |")
    for store, rows in results.items():
        for key in rows[0]:
            values = [row[key] for row in rows]
            print(f"| {store}: {key} | {min(values)} | {max(values)} |")
    print(f"\nAll checks held in {args.repeats} of {args.repeats} repeats.")


if __name__ == "__main__":
    main()

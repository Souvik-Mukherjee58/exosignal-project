"""One limit for two machines, counted in a real Redis (docs/design/redis-rate-limiting.md, docs/adr/0016).

A "machine" is a real uvicorn server with two worker processes and its own temporary directory, so its own SQLite file.
Every repeat drives all four workers at the same time, each over its own keep-alive connection.

SYNTHETIC TEST DATA: client addresses are from the benchmarking range 198.18.0.0/15 (RFC 2544), a new one per use.
"""

import contextlib
import itertools
import json
import threading
import time
from pathlib import Path
from typing import Dict, Iterator, List

import pytest
import redis

from app.config import Settings
from app.rate_limit_redis import KEY_PREFIX, FallbackStore, RedisStore
from app.rate_limit_store import Decision, InMemoryStore, StoreUnavailable
from tests.live_server import (
    LiveServer,
    WorkerConnection,
    at_once,
    free_port,
    limit_env,
    live_server,
    one_connection_per_worker,
)
from tests.redis_server import RedisServer, redis_server

LIMIT = 20
REPEATS = 20
_numbers = itertools.count(1)


def new_client() -> str:
    number = next(_numbers)
    return f"198.18.{number // 250}.{number % 250 + 1}"


@pytest.fixture(scope="module")
def server() -> Iterator[RedisServer]:
    with redis_server() as running:
        yield running


@contextlib.contextmanager
def two_machines(root: Path, **env: str) -> Iterator[List[LiveServer]]:
    with contextlib.ExitStack() as running:
        yield [running.enter_context(live_server(root / name, 2, **env)) for name in ("machine-a", "machine-b")]


@contextlib.contextmanager
def every_worker(machines: List[LiveServer]) -> Iterator[List[WorkerConnection]]:
    with contextlib.ExitStack() as open_connections:
        yield [
            connection
            for machine in machines
            for connection in open_connections.enter_context(one_connection_per_worker(machine.port, 2))
        ]


@pytest.fixture(scope="module")
def with_redis(server: RedisServer, tmp_path_factory) -> Iterator[List[LiveServer]]:
    """The timeout is long: a slow test machine must not turn a slow answer into a fallback."""
    env = {**limit_env(LIMIT), "RATE_LIMIT_STORE": "redis", "REDIS_URL": server.url, "RATE_LIMIT_REDIS_TIMEOUT": "10"}
    with two_machines(tmp_path_factory.mktemp("redis"), **env) as machines:
        yield machines


@pytest.fixture(scope="module")
def with_sqlite(tmp_path_factory) -> Iterator[List[LiveServer]]:
    with two_machines(tmp_path_factory.mktemp("sqlite"), **limit_env(LIMIT)) as machines:
        yield machines


# --- Two machines -----------------------------------------------------------


@pytest.mark.parametrize("repeat", range(REPEATS))
def test_two_machines_with_redis_allow_the_limit_once(with_redis: List[LiveServer], repeat: int) -> None:
    with every_worker(with_redis) as connections:
        codes = at_once(connections, new_client(), LIMIT)
        assert (codes.count(200), codes.count(429)) == (LIMIT, 3 * LIMIT)
        assert [c.metrics()["redis"]["fallback_checks"] for c in connections] == [0] * 4


@pytest.mark.parametrize("repeat", range(REPEATS))
def test_two_machines_with_sqlite_only_allow_it_twice(with_sqlite: List[LiveServer], repeat: int) -> None:
    with every_worker(with_sqlite) as connections:
        codes = at_once(connections, new_client(), LIMIT)
    assert (codes.count(200), codes.count(429)) == (2 * LIMIT, 2 * LIMIT)


# --- Redis goes away and comes back -----------------------------------------


@pytest.fixture(scope="module")
def short_timeout(server: RedisServer, tmp_path_factory) -> Iterator[List[LiveServer]]:
    """The default timeout, as in production."""
    env = {**limit_env(LIMIT), "RATE_LIMIT_STORE": "redis", "REDIS_URL": server.url}
    with two_machines(tmp_path_factory.mktemp("outage"), **env) as machines:
        yield machines


def _events(machine: LiveServer) -> List[str]:
    lines = machine.log.read_text("utf-8", "replace").splitlines()
    return [json.loads(line).get("event") for line in lines if line.startswith("{")]


def _available(connections: List[WorkerConnection]) -> List[int]:
    return [c.metrics()["redis"]["available"] for c in connections]


def _wait_until_shared(connections: List[WorkerConnection]) -> None:
    """Every worker tries Redis again within a second, when a request makes it check."""
    deadline = time.monotonic() + 30
    while True:
        assert {code for c in connections for code in c.statuses(new_client(), 1)} == {200}
        if _available(connections) == [1] * len(connections):
            return
        assert time.monotonic() < deadline, "the workers did not go back to Redis"
        time.sleep(0.1)


def test_redis_killed_under_load_falls_back_to_each_machine_and_the_shared_limit_returns(
    server: RedisServer, short_timeout: List[LiveServer]
) -> None:
    with every_worker(short_timeout) as connections, every_worker(short_timeout) as load:
        _wait_until_shared(connections)
        codes: List[int] = []
        done = threading.Event()

        def keep_asking() -> None:
            while not done.is_set():
                codes.extend(at_once(load, new_client(), 5))

        asking = threading.Thread(target=keep_asking)
        asking.start()
        try:
            time.sleep(0.2)
            server.kill()
            time.sleep(0.5)
        finally:
            done.set()
            asking.join(60)
        try:
            assert codes and set(codes) <= {200, 429}  # never a 5xx, whatever the request was doing

            down = at_once(connections, new_client(), LIMIT)
            assert (down.count(200), down.count(429)) == (2 * LIMIT, 2 * LIMIT)  # each machine's SQLite limit
            assert _available(connections) == [0] * 4
            for connection in connections:
                metrics = connection.metrics()["redis"]
                assert metrics["fallback_checks"] >= LIMIT
                assert sum(metrics["errors"].values()) >= 1
            assert all("rate_limit_redis_down" in _events(machine) for machine in short_timeout)
        finally:
            server.start()

        _wait_until_shared(connections)
        again = at_once(connections, new_client(), LIMIT)
        assert (again.count(200), again.count(429)) == (LIMIT, 3 * LIMIT)
        assert all("rate_limit_redis_up" in _events(machine) for machine in short_timeout)


def test_a_frozen_redis_costs_one_timeout_a_second_not_one_per_request(
    server: RedisServer, short_timeout: List[LiveServer]
) -> None:
    with every_worker(short_timeout) as connections:
        _wait_until_shared(connections)
        with server.frozen():
            started = time.monotonic()
            codes = at_once(connections, new_client(), 2 * LIMIT)
            seconds = time.monotonic() - started
            assert set(codes) == {200, 429}
            assert {reason for c in connections for reason in c.metrics()["redis"]["errors"]} >= {"redis_timeout"}
        assert seconds < 2 * LIMIT * 0.25 / 2  # a timeout for every request would take 2 x LIMIT x 0.25 s
        _wait_until_shared(connections)


# --- The Redis store --------------------------------------------------------


@pytest.fixture
def store(server: RedisServer) -> Iterator[RedisStore]:
    opened = RedisStore(server.url, timeout=10)
    yield opened
    opened.close()


def test_the_store_allows_the_limit_then_rejects_and_counts_only_what_it_allowed(store: RedisStore) -> None:
    client, now = new_client(), 1000.0
    decisions = [store.hit(client, 3, now, 60) for _ in range(5)]
    assert [d.allowed for d in decisions] == [True, True, True, False, False]
    assert [d.count for d in decisions] == [1, 2, 3, 3, 3]


# The two tests below never compare Redis's clock with this computer's: Docker Desktop's clock steps back by most of a second
# about twice a minute (measured on 2026-12-28).


def test_the_oldest_request_is_reported_on_the_callers_clock(store: RedisStore, server: RedisServer) -> None:
    client = new_client()
    assert store.hit(client, 2, 1000.0, 60).oldest == pytest.approx(1000.0, abs=0.001)
    with redis.Redis.from_url(server.url) as raw:
        raw.zincrby(KEY_PREFIX + client, -10_000_000, raw.zrange(KEY_PREFIX + client, 0, 0)[0])  # recorded 10 s earlier
    later = store.hit(client, 2, 5000.0, 60).oldest  # a machine whose clock is far ahead
    assert later == pytest.approx(5000.0 - 10, abs=3)


def test_a_slot_is_free_again_after_the_window_and_the_key_expires(store: RedisStore, server: RedisServer) -> None:
    client = new_client()
    assert [store.hit(client, 1, 0.0, 0.5).allowed for _ in range(2)] == [True, False]
    with redis.Redis.from_url(server.url) as raw:
        ((_, recorded),) = raw.zrange(KEY_PREFIX + client, 0, 0, withscores=True)
        assert raw.pexpiretime(KEY_PREFIX + client) - recorded / 1000 == pytest.approx(500, abs=20)
        deadline = time.monotonic() + 10
        while raw.exists(KEY_PREFIX + client):
            assert time.monotonic() < deadline
            time.sleep(0.05)
    assert store.hit(client, 1, 0.0, 0.5).allowed


def test_an_answer_that_is_an_error_is_store_unavailable(store: RedisStore, server: RedisServer) -> None:
    client = new_client()
    with redis.Redis.from_url(server.url) as raw:
        raw.set(KEY_PREFIX + client, "SYNTHETIC TEST DATA: not a sorted set", ex=60)
    with pytest.raises(StoreUnavailable) as refused:
        store.hit(client, 1, 0.0, 60)
    assert refused.value.reason == "redis_error"


def test_an_unreachable_redis_is_store_unavailable_and_the_error_names_no_password() -> None:
    store = RedisStore(f"redis://user:SYNTHETIC-PASSWORD@127.0.0.1:{free_port()}/0", timeout=0.25)
    with pytest.raises(StoreUnavailable) as refused:
        store.hit(new_client(), 1, 0.0, 60)
    assert refused.value.reason in ("redis_unreachable", "redis_timeout")
    assert "SYNTHETIC-PASSWORD" not in str(refused.value)


# --- Falling back -----------------------------------------------------------


class _Switched:
    """A shared store that can be turned off."""

    def __init__(self) -> None:
        self.up, self.asked = True, 0

    def hit(self, key: str, limit: int, now: float, window: float) -> Decision:
        self.asked += 1
        if not self.up:
            raise StoreUnavailable("redis_unreachable", "SYNTHETIC failure")
        return Decision(True, 1, now)


def test_the_shared_store_is_left_alone_for_a_second_after_a_failure(monkeypatch) -> None:
    clock = [100.0]
    monkeypatch.setattr("app.rate_limit_redis.time.monotonic", lambda: clock[0])
    shared = _Switched()
    store = FallbackStore(shared, InMemoryStore)
    shared.up = False
    for _ in range(10):
        store.hit("client", 5, clock[0], 60)
    assert shared.asked == 1
    assert store.metrics() == {"available": 0, "fallback_checks": 10, "errors": {"redis_unreachable": 1}}
    clock[0] += 1.0
    shared.up = True
    store.hit("client", 5, clock[0], 60)
    assert shared.asked == 2
    assert store.metrics()["available"] == 1


def test_a_local_store_that_cannot_open_does_not_stop_the_shared_one() -> None:
    def cannot_open() -> InMemoryStore:
        raise StoreUnavailable("readonly", "SYNTHETIC failure")

    shared = _Switched()
    store = FallbackStore(shared, cannot_open)
    assert store.hit("client", 5, 0.0, 60).allowed
    shared.up = False
    with pytest.raises(StoreUnavailable) as both:  # the middleware then counts in the worker's memory
        store.hit("client", 5, 0.0, 60)
    assert both.value.reason == "readonly"


# --- Configuration ----------------------------------------------------------


@pytest.mark.parametrize("url", [None, "", "http://user:SYNTHETIC-PASSWORD@example.test"])
def test_redis_needs_a_redis_url_and_the_error_does_not_show_it(url: str, monkeypatch) -> None:
    values: Dict[str, str] = {} if url is None else {"REDIS_URL": url}
    monkeypatch.delenv("REDIS_URL", raising=False)
    settings = Settings(_env_file=None, RATE_LIMIT_STORE="redis", **values)
    with pytest.raises(ValueError, match="needs REDIS_URL") as refused:
        settings.redis_url()
    assert "SYNTHETIC-PASSWORD" not in str(refused.value) + repr(settings)

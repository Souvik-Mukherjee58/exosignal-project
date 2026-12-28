"""The default rate limit with two real uvicorn workers (docs/design/d1-rate-limiting.md, docs/adr/0015): one client
gets the limit once, not once per worker. The same traffic against the memory store shows the leak this prevents.

Every repeat drives both workers at the same time, each over its own keep-alive connection, so a result can never
come from one worker answering everything.

SYNTHETIC TEST DATA: client addresses are from documentation ranges (RFC 5737), one per repeat, so each repeat starts
with an empty window without restarting the server.
"""

from typing import Iterator

import pytest

from app.config import Settings
from tests.live_server import LiveServer, at_once, limit_env, live_server, one_connection_per_worker

LIMIT = 30
REPEATS = 20


@pytest.fixture(scope="module")
def default_store(tmp_path_factory) -> Iterator[LiveServer]:
    with live_server(tmp_path_factory.mktemp("default"), workers=2, **limit_env(LIMIT)) as server:
        yield server


@pytest.fixture(scope="module")
def memory_store(tmp_path_factory) -> Iterator[LiveServer]:
    env = {**limit_env(LIMIT), "RATE_LIMIT_STORE": "memory"}
    with live_server(tmp_path_factory.mktemp("memory"), workers=2, **env) as server:
        yield server


def test_the_default_store_is_sqlite(monkeypatch) -> None:
    monkeypatch.delenv("RATE_LIMIT_STORE", raising=False)
    assert Settings(_env_file=None).RATE_LIMIT_STORE == "sqlite"


@pytest.mark.parametrize("repeat", range(REPEATS))
def test_two_workers_allow_the_limit_once_by_default(default_store: LiveServer, repeat: int) -> None:
    with one_connection_per_worker(default_store.port, 2) as connections:
        codes = at_once(connections, f"192.0.2.{repeat + 1}", 2 * LIMIT)
        assert (codes.count(200), codes.count(429)) == (LIMIT, 3 * LIMIT)
        assert [c.metrics()["fallback_checks"] for c in connections] == [0, 0]


@pytest.mark.parametrize("repeat", range(REPEATS))
def test_with_the_memory_store_two_workers_allow_it_twice(memory_store: LiveServer, repeat: int) -> None:
    with one_connection_per_worker(memory_store.port, 2) as connections:
        codes = at_once(connections, f"198.51.100.{repeat + 1}", 2 * LIMIT)
    assert (codes.count(200), codes.count(429)) == (2 * LIMIT, 2 * LIMIT)


def test_the_workers_share_the_default_file(default_store: LiveServer) -> None:
    assert (default_store.tmp / f"exosignal-ratelimit-{default_store.port}.sqlite3").is_file()

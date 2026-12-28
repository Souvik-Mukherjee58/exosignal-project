"""A real Redis for tests and for scripts/measure_rate_limit.py: started, killed, frozen and started again with Docker.

In CI it is the job's service container (TEST_REDIS_CONTAINER, published on port 6379). Anywhere else a container is
started for the session and removed afterwards. Without Docker the tests that need Redis fail; they are never skipped.
"""

import contextlib
import os
import subprocess
import time
import uuid
from dataclasses import dataclass
from typing import Iterator

import redis

from tests.live_server import free_port

IMAGE = "redis:7.4.7-alpine"


def _docker(*args: str) -> str:
    try:
        done = subprocess.run(["docker", *args], capture_output=True, text=True, timeout=120)
    except FileNotFoundError as error:
        raise RuntimeError("these tests need a real Redis: start Docker, or set TEST_REDIS_CONTAINER") from error
    if done.returncode != 0:
        raise RuntimeError(f"docker {args[0]} failed: {done.stderr.strip()[-500:]}")
    return done.stdout.strip()


@dataclass
class RedisServer:
    container: str
    port: int

    @property
    def url(self) -> str:
        return f"redis://127.0.0.1:{self.port}/0"

    def wait_until_ready(self) -> None:
        deadline = time.monotonic() + 60
        with redis.Redis.from_url(self.url, socket_timeout=1, socket_connect_timeout=1) as client:
            while True:
                try:
                    client.ping()
                    return
                except redis.RedisError:
                    if time.monotonic() > deadline:
                        raise
                    time.sleep(0.05)

    def kill(self) -> None:
        _docker("kill", self.container)

    def start(self) -> None:
        _docker("start", self.container)
        self.wait_until_ready()

    @contextlib.contextmanager
    def frozen(self) -> Iterator[None]:
        """The process is stopped but its connections stay open: nothing answers and nothing is refused."""
        _docker("pause", self.container)
        try:
            yield
        finally:
            _docker("unpause", self.container)
            self.wait_until_ready()


@contextlib.contextmanager
def redis_server() -> Iterator[RedisServer]:
    given = os.environ.get("TEST_REDIS_CONTAINER")
    if given:
        server = RedisServer(given, 6379)
        server.wait_until_ready()
        yield server
        return
    port = free_port()  # fixed for the container's life, so it is the same after a restart
    name = f"exosignal-test-redis-{uuid.uuid4().hex[:8]}"
    _docker("run", "-d", "--name", name, "-p", f"127.0.0.1:{port}:6379", IMAGE)
    try:
        server = RedisServer(name, port)
        server.wait_until_ready()
        yield server
    finally:
        _docker("rm", "-f", name)

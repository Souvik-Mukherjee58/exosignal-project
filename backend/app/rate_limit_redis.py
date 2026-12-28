"""The rate limit shared by several machines (docs/design/redis-rate-limiting.md, docs/adr/0016).

`RedisStore` keeps the same exact sliding log as the other stores, one sorted set per client, and decides in one Lua
script, so two machines cannot both take the last slot. The script reads Redis's clock: machines whose clocks differ
still agree on the window.

`FallbackStore` asks Redis first and the machine's own SQLite store when Redis does not answer. After a failure it leaves
Redis alone for `RETRY_SECONDS`, then lets one check try again, so an outage costs one timeout per worker per second, not
one per request, and the shared limit comes back by itself.
"""

import logging
import threading
import time
import uuid
from typing import Any, Callable, Dict, Optional

import redis
from redis.backoff import NoBackoff
from redis.retry import Retry

from app.events import Event, log_event
from app.rate_limit_store import Decision, RateLimitStore, StoreUnavailable

logger = logging.getLogger(__name__)

KEY_PREFIX = "exosignal:ratelimit:"

# KEYS[1] the client's log; ARGV: limit, window in microseconds, a unique member name.
# Returns allowed (0 or 1), the requests in the window, and the age of the oldest one in microseconds.
HIT = """
local time = redis.call('TIME')
local now = time[1] * 1000000 + time[2]
redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', now - ARGV[2])
local count = redis.call('ZCARD', KEYS[1])
local allowed = 0
if count < tonumber(ARGV[1]) then
  redis.call('ZADD', KEYS[1], now, ARGV[3])
  redis.call('PEXPIRE', KEYS[1], math.ceil(ARGV[2] / 1000))
  allowed, count = 1, count + 1
end
local oldest = redis.call('ZRANGE', KEYS[1], 0, 0, 'WITHSCORES')[2]
return {allowed, count, oldest and now - oldest or -1}
"""


class RedisStore:
    """A sliding log in Redis. Connects on the first check; every wait is bounded by `timeout` seconds."""

    def __init__(self, url: str, timeout: float = 0.25) -> None:
        # No retries: the caller has a fallback, and a retry would double the wait.
        self._client = redis.Redis.from_url(
            url, socket_connect_timeout=timeout, socket_timeout=timeout, retry=Retry(NoBackoff(), 0)
        )
        self._hit = self._client.register_script(HIT)

    def hit(self, key: str, limit: int, now: float, window: float) -> Decision:
        """`now` only places the answer on the caller's clock; the window is measured on Redis's."""
        try:
            reply: Any = self._hit(keys=[KEY_PREFIX + key], args=[limit, int(window * 1_000_000), uuid.uuid4().hex])
        except redis.TimeoutError as error:
            raise StoreUnavailable("redis_timeout", type(error).__name__) from error
        except redis.ConnectionError as error:
            raise StoreUnavailable("redis_unreachable", type(error).__name__) from error
        except redis.RedisError as error:  # refused: wrong password, out of memory, read-only replica
            raise StoreUnavailable("redis_error", type(error).__name__) from error
        allowed, count, age = (int(value) for value in reply)
        return Decision(bool(allowed), count, None if age < 0 else now - age / 1_000_000)

    def close(self) -> None:
        self._client.close()


class FallbackStore:
    """`shared` while it answers, else the store `open_local` returns, opened when first needed. Raises StoreUnavailable
    only when that one cannot answer either."""

    RETRY_SECONDS = 1.0
    LOG_EVERY_SECONDS = 60.0

    def __init__(self, shared: RateLimitStore, open_local: Callable[[], RateLimitStore]) -> None:
        self._shared, self._open_local = shared, open_local
        self._local: Optional[RateLimitStore] = None
        self._lock = threading.Lock()
        self._down = False
        self._retry_at = 0.0
        self._logged_at = float("-inf")
        self._fallback_checks = 0
        self._errors: Dict[str, int] = {}

    def _may_ask_shared(self) -> bool:
        with self._lock:
            now = time.monotonic()
            if not self._down:
                return True
            if now < self._retry_at:
                return False
            self._retry_at = now + self.RETRY_SECONDS  # this check tries; the others keep to the fallback meanwhile
            return True

    def _failed(self, error: StoreUnavailable) -> None:
        with self._lock:
            now = time.monotonic()
            self._down, self._retry_at = True, now + self.RETRY_SECONDS
            self._errors[error.reason] = self._errors.get(error.reason, 0) + 1
            log = now - self._logged_at >= self.LOG_EVERY_SECONDS
            if log:
                self._logged_at = now
        if log:
            message = "Redis does not answer (%s): the rate limit is per machine until it does"
            log_event(logger, logging.WARNING, Event.RATE_LIMIT_REDIS_DOWN, message, error)

    def _answered(self) -> None:
        if not self._down:
            return
        with self._lock:
            was_down, self._down, self._logged_at = self._down, False, float("-inf")
        if was_down:
            message = "Redis answers again: the rate limit is shared"
            log_event(logger, logging.WARNING, Event.RATE_LIMIT_REDIS_UP, message)

    def hit(self, key: str, limit: int, now: float, window: float) -> Decision:
        if self._may_ask_shared():
            try:
                decision = self._shared.hit(key, limit, now, window)
            except StoreUnavailable as error:
                self._failed(error)
            else:
                self._answered()
                return decision
        with self._lock:
            self._fallback_checks += 1
            if self._local is None:
                self._local = self._open_local()
        return self._local.hit(key, limit, now, window)

    def metrics(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "available": 0 if self._down else 1,
                "fallback_checks": self._fallback_checks,
                "errors": dict(self._errors),
            }

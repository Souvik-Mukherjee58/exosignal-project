"""Rate limiting per client IP (docs/design/d1-rate-limiting.md).

With a `store_factory` (settings RATE_LIMIT_STORE=sqlite, the default) every worker on the machine counts in one SQLite
file; without one (RATE_LIMIT_STORE=memory) each worker counts alone, so N workers allow N x the limit. The file
is opened on the first rate-limited request, with the port that request arrived on in its default name. A check that
the shared store cannot answer (StoreUnavailable) falls back to the worker's own count, is counted by reason, and is
logged once a minute per reason.
"""

import logging
import os
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import anyio
import anyio.to_thread
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp

from app.config import Settings
from app.events import Event, log_event
from app.log_context import resolve_request_id
from app.probe_paths import PROBE_AND_DOC_PATHS
from app.rate_limit_store import Decision, InMemoryStore, RateLimitStore, SQLiteStore, StoreUnavailable

logger = logging.getLogger(__name__)

# Upper bounds (seconds) of the check-duration buckets at /metrics. From M2: p50 0.03 ms, p95 0.1 ms, the longest
# single check 133 ms with 4 processes; 0.25 s is the default busy timeout.
CHECK_SECONDS_BUCKETS = (0.0001, 0.001, 0.01, 0.1, 0.25, 1.0)

REDIS_CHECK_THREADS = 8  # checks one worker sends to Redis at the same time

StoreFactory = Callable[[int], RateLimitStore]  # the port the request arrived on -> the store to count in


def default_store_path(port: int) -> Path:
    """<system temp directory>/exosignal-ratelimit-<port>.sqlite3 (decision D1-Q1)."""
    return Path(tempfile.gettempdir()) / f"exosignal-ratelimit-{port}.sqlite3"


def sqlite_store_factory(path: Optional[Path], busy_timeout: float) -> StoreFactory:
    """A factory for SQLiteStore at `path`, or at the default path for the request's port when `path` is None."""

    def make(port: int) -> SQLiteStore:
        return SQLiteStore(Path(path) if path else default_store_path(port), busy_timeout=busy_timeout)

    return make


def redis_store_factory(url: str, timeout: float, local: StoreFactory) -> StoreFactory:
    """A factory for the store shared by all machines, with `local` as each machine's fallback."""
    from app.rate_limit_redis import FallbackStore, RedisStore  # only a deployment that uses Redis loads its client

    return lambda port: FallbackStore(RedisStore(url, timeout), lambda: local(port))


def store_options(settings: Settings) -> Dict[str, Any]:
    """The middleware's store arguments for the configured RATE_LIMIT_STORE."""
    if settings.RATE_LIMIT_STORE == "memory":
        return {}
    sqlite = sqlite_store_factory(settings.RATE_LIMIT_STORE_PATH, settings.RATE_LIMIT_STORE_BUSY_TIMEOUT)
    if settings.RATE_LIMIT_STORE == "sqlite":
        return {"store_factory": sqlite}
    url = settings.redis_url()
    shared = redis_store_factory(url, settings.RATE_LIMIT_REDIS_TIMEOUT, local=sqlite)
    return {"store_factory": shared, "store_name": "redis", "check_threads": REDIS_CHECK_THREADS}


class RateLimitingMiddleware(BaseHTTPMiddleware):
    """
    Sliding-window rate limiting per client IP.

    Default: 120 requests/minute per IP (configurable via settings.RATE_LIMIT_PER_MINUTE).
    Exempts liveness/readiness probes (/health, /ready, /metrics) and API documentation.
    """

    MAX_TRACKED_CLIENTS = 10_000
    LOG_EVERY_SECONDS = 60.0

    def __init__(
        self,
        app: ASGIApp,
        requests_per_minute: int = 120,
        trusted_proxy_hops: int = 0,
        store_factory: Optional[StoreFactory] = None,
        store_name: str = "sqlite",
        check_threads: int = 1,
    ) -> None:
        super().__init__(app)
        self.limit = requests_per_minute
        self.trusted_proxy_hops = max(0, trusted_proxy_hops)
        self.window_seconds = 60.0
        self._local = InMemoryStore(max_tracked=self.MAX_TRACKED_CLIENTS)
        self._exempt_paths = PROBE_AND_DOC_PATHS
        self._store_factory = store_factory
        self._store_name = store_name if store_factory is not None else "memory"
        self._check_threads = check_threads
        self._shared: Any = None
        self._limiter: Optional[anyio.CapacityLimiter] = None
        self._open_lock = threading.Lock()
        self._last_logged: Dict[str, float] = {}
        self._recreated_seen = 0
        self.counters: Dict[str, Any] = {"allowed": 0, "rejected": 0, "fallback_checks": 0, "store_errors": {}}
        self._bucket_counts = [0] * (len(CHECK_SECONDS_BUCKETS) + 1)
        self._check_count = 0
        self._check_sum = 0.0

    def _observe(self, seconds: float) -> None:
        index = next(
            (i for i, bound in enumerate(CHECK_SECONDS_BUCKETS) if seconds <= bound), len(CHECK_SECONDS_BUCKETS)
        )
        self._bucket_counts[index] += 1
        self._check_count += 1
        self._check_sum += seconds

    def metrics_snapshot(self) -> Dict[str, Any]:
        """This worker's counters (decision D1-Q2: per worker; aggregation across workers is D3's)."""
        cumulative, running = [], 0
        for bound, count in zip([*CHECK_SECONDS_BUCKETS, "+Inf"], self._bucket_counts):
            running += count
            cumulative.append({"le": bound, "count": running})
        return {
            "scope": "per_worker",
            "worker_pid": os.getpid(),  # which worker answered: the counters below are its own
            "store": self._store_name,
            "allowed": self.counters["allowed"],
            "rejected": self.counters["rejected"],
            "fallback_checks": self.counters["fallback_checks"],
            "store_errors": dict(self.counters["store_errors"]),
            "store_recreated": self._recreated_seen,
            "check_seconds": {"buckets": cumulative, "count": self._check_count, "sum": round(self._check_sum, 6)},
            **({"redis": self._shared.metrics()} if self._store_name == "redis" and self._shared else {}),
        }

    # The worker's own counts, under the names tests and tests/conftest.py use.
    @property
    def _history(self) -> Dict[str, List[float]]:
        return self._local._history

    @_history.setter
    def _history(self, value: Dict[str, List[float]]) -> None:
        self._local._history = value

    @property
    def _lock(self) -> threading.Lock:
        return self._local._lock

    def _evict_stale(self, cutoff: float) -> None:
        """Drop clients with no request inside the window; called under the lock when the map is large."""
        self._local._evict_stale(cutoff)

    def client_ip(self, request: Request) -> str:
        """Client address that the operator's proxies vouch for.

        X-Forwarded-For is client-controlled except for the entries appended by our own proxies, so with
        N trusted hops the client is the N-th entry from the right. With 0 hops the header is ignored
        (otherwise anyone could bypass the limit by sending a random X-Forwarded-For).
        """
        direct = request.client.host if request.client else "unknown"
        if self.trusted_proxy_hops == 0:
            return direct
        hops = [h.strip() for h in request.headers.get("x-forwarded-for", "").split(",") if h.strip()]
        if len(hops) >= self.trusted_proxy_hops:
            return hops[-self.trusted_proxy_hops]
        return direct

    def _shared_store(self, port: int) -> Any:
        """The shared store, opened on first use; a failed open is retried on the next request."""
        with self._open_lock:
            if self._shared is None:
                self._shared = self._store_factory(port)  # type: ignore[misc]
            return self._shared

    def _thread_limiter(self) -> anyio.CapacityLimiter:
        """A dedicated limiter (created on the loop): blocked checks never take threads from the shared pool that
        sync endpoints use. One token for SQLite, which serialises its checks on its own lock anyway; more for Redis,
        where a check waits for the network."""
        if self._limiter is None:
            self._limiter = anyio.CapacityLimiter(self._check_threads)
        return self._limiter

    def _shared_hit(self, port: int, key: str, limit: int, now: float) -> Decision:
        store = self._shared_store(port)
        decision: Decision = store.hit(key, limit, now, self.window_seconds)
        recreated = getattr(store, "recreated", 0)
        if recreated > self._recreated_seen:  # the store's own log line names the files
            self._recreated_seen = recreated
            message = "Rate-limit store was corrupt and has been recreated (%d since this worker started)"
            log_event(logger, logging.ERROR, Event.RATE_LIMIT_STORE_RECREATED, message, recreated)
        return decision

    def _fallback(self, error: StoreUnavailable) -> None:
        errors = self.counters["store_errors"]
        errors[error.reason] = errors.get(error.reason, 0) + 1
        self.counters["fallback_checks"] += 1
        now = time.monotonic()
        last = self._last_logged.get(error.reason)
        if last is None or now - last >= self.LOG_EVERY_SECONDS:
            self._last_logged[error.reason] = now
            message = "Rate-limit store unavailable (%s); counting in this worker only: %s"
            log_event(logger, logging.WARNING, Event.RATE_LIMIT_STORE_FALLBACK, message, error.reason, error)

    async def _check(self, request: Request, key: str, limit: int) -> "tuple[Decision, float]":
        """The decision and the `now` it was made at (the clock of the store that made it)."""
        if self._store_factory is not None:
            server = request.scope.get("server") or ("", 0)
            now = time.time()  # the shared store needs a clock every process agrees on
            try:
                # Off the event loop: a check can wait up to the busy timeout for the store's lock
                # (docs/design/d1-rate-limiting.md, the event-loop failure mode).
                decision = await anyio.to_thread.run_sync(
                    self._shared_hit, int(server[1] or 0), key, limit, now, limiter=self._thread_limiter()
                )
                return decision, now
            except StoreUnavailable as error:
                self._fallback(error)
        now = time.monotonic()
        return self._local.hit(key, limit, now, self.window_seconds), now

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        request.app.state.rate_limiter = self  # /metrics reports this worker's counters
        path = request.url.path
        limit = getattr(request.app.state, "rate_limit_per_minute", None)
        if limit is None:
            limit = self.limit

        if path in self._exempt_paths or limit <= 0:
            return await call_next(request)

        started = time.perf_counter()
        decision, now = await self._check(request, self.client_ip(request), limit)
        self._observe(time.perf_counter() - started)
        if not decision.allowed:
            self.counters["rejected"] += 1
            req_id = resolve_request_id(request)
            oldest = decision.oldest if decision.oldest is not None else now
            return JSONResponse(
                status_code=429,
                headers={
                    "Retry-After": "60",
                    "X-RateLimit-Limit": str(limit),
                    "X-RateLimit-Remaining": "0",
                    "X-RateLimit-Reset": str(int(time.time() + (oldest + self.window_seconds - now))),
                    "X-Request-ID": req_id,
                },
                content={
                    "detail": f"Rate limit exceeded. Maximum {limit} requests per minute allowed.",
                    "error": {
                        "code": "RATE_LIMIT_EXCEEDED",
                        "message": f"Rate limit of {limit} requests per minute exceeded.",
                        "status_code": 429,
                        "request_id": req_id,
                        "details": {"limit_per_minute": limit, "retry_after_seconds": 60},
                    },
                },
            )

        self.counters["allowed"] += 1
        response = await call_next(request)
        response.headers["X-RateLimit-Limit"] = str(limit)
        response.headers["X-RateLimit-Remaining"] = str(max(0, limit - decision.count))
        return response

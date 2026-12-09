"""Structured JSON logging and request observability middleware for ExoSignal.

Provides:
1. JSON-structured log output (machine-parseable by ELK, Datadog, CloudWatch).
2. Per-request correlation IDs (X-Request-ID header propagation via contextvars).
3. Request/response timing metrics with automatic slow-query alerting.
4. In-memory sliding-window rate limiting per client IP with Retry-After.
5. ETag and Cache-Control header injection for immutable artifact version caching (304 Not Modified).
"""

import hashlib
import logging
import threading
import time
from typing import Dict, List, Optional

from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp

from app.log_context import (
    HTTP_STATUS_TO_CODE as HTTP_STATUS_TO_CODE,
)
from app.log_context import (
    UNEXPECTED_ERROR_MESSAGE as UNEXPECTED_ERROR_MESSAGE,
)
from app.log_context import (
    JSONFormatter as JSONFormatter,
)
from app.log_context import (
    build_error_response as build_error_response,
)
from app.log_context import (
    configure_logging as configure_logging,
)
from app.log_context import (  # moved to app.log_context; re-exported here, callers unchanged
    request_id_ctx as request_id_ctx,
)
from app.log_context import (
    resolve_request_id as resolve_request_id,
)

logger = logging.getLogger(__name__)


class RequestTracingMiddleware(BaseHTTPMiddleware):
    """
    HTTP middleware that attaches correlation IDs and timing to every request.

    Features:
    - Propagates or generates X-Request-ID for distributed tracing.
    - Sets request_id context variable for unified structured log emission.
    - Logs request start and completion with execution latency.
    - Emits warnings for slow requests (> 500ms).
    - Attaches timing headers (X-Process-Time, X-Request-ID) to all responses.
    """

    SLOW_REQUEST_THRESHOLD_MS = 500.0

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        # Propagate or generate request ID
        request_id = resolve_request_id(request)
        token = request_id_ctx.set(request_id)
        start_time = time.perf_counter()

        logger = logging.getLogger("exosignal.http")

        # Log request start
        logger.info(
            f"{request.method} {request.url.path}",
            extra={
                "request_id": request_id,
                "method": request.method,
                "path": str(request.url.path),
                "client_ip": request.client.host if request.client else "unknown",
                "user_agent": request.headers.get("user-agent", "")[:100],
            },
        )

        try:
            response = await call_next(request)
        except Exception:
            duration_ms = (time.perf_counter() - start_time) * 1000
            logger.error(
                f"Unhandled exception on {request.method} {request.url.path}",
                extra={
                    "request_id": request_id,
                    "method": request.method,
                    "path": str(request.url.path),
                    "duration_ms": round(duration_ms, 2),
                    "status_code": 500,
                },
                exc_info=True,
            )
            # Answered here, inside the request's scope, so the 500 carries its request ID like every other error.
            # (Starlette sends exceptions that leave this middleware to its outermost handler, after the ID is gone.)
            response = build_error_response(500, UNEXPECTED_ERROR_MESSAGE, "Internal server error", request_id)

        duration_ms = (time.perf_counter() - start_time) * 1000

        # Attach response headers
        response.headers["X-Request-ID"] = request_id
        response.headers["X-Process-Time"] = f"{duration_ms:.2f}ms"

        # Log completion
        log_level = logging.WARNING if duration_ms > self.SLOW_REQUEST_THRESHOLD_MS else logging.INFO
        logger.log(
            log_level,
            f"{request.method} {request.url.path} → {response.status_code} ({duration_ms:.1f}ms)"
            + (" [SLOW]" if duration_ms > self.SLOW_REQUEST_THRESHOLD_MS else ""),
            extra={
                "request_id": request_id,
                "method": request.method,
                "path": str(request.url.path),
                "status_code": response.status_code,
                "duration_ms": round(duration_ms, 2),
            },
        )

        request_id_ctx.reset(token)
        return response


# Monitoring probes and documentation: never rate limited, never cached.
PROBE_AND_DOC_PATHS = frozenset(
    {"/health", "/ready", "/metrics", "/api/v1/health", "/api/v1/metrics", "/docs", "/redoc", "/openapi.json"}
)

# Part of every ETag. Raise it whenever code changes an answer for the same artifact; otherwise a 304 keeps the
# old answer alive in caches.
RESPONSE_REVISION = "2"

# Responses that can change while the artifact version stays the same (registry state, live measurements),
# so an ETag derived from the artifact version would serve stale data.
DYNAMIC_PATH_PREFIXES = ("/api/v1/models/registry/", "/api/v1/system/")


class RateLimitingMiddleware(BaseHTTPMiddleware):
    """
    Lightweight in-memory sliding-window rate limiting per client IP.

    Default: 120 requests/minute per IP (configurable via settings.RATE_LIMIT_PER_MINUTE).
    Exempts liveness/readiness probes (/health, /ready, /metrics) and API documentation.
    """

    # Known limits of this design (documented, not hidden): state is per process, so N workers or
    # instances allow N x limit; a shared store (e.g. Redis) or the edge/CDN is needed for a global limit.
    MAX_TRACKED_CLIENTS = 10_000

    def __init__(self, app: ASGIApp, requests_per_minute: int = 120, trusted_proxy_hops: int = 0) -> None:
        super().__init__(app)
        self.limit = requests_per_minute
        self.trusted_proxy_hops = max(0, trusted_proxy_hops)
        self.window_seconds = 60.0
        self._history: Dict[str, List[float]] = {}
        self._lock = threading.Lock()
        self._exempt_paths = PROBE_AND_DOC_PATHS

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

    def _evict_stale(self, cutoff: float) -> None:
        """Drop clients with no request inside the window; called under the lock when the map is large."""
        stale = [ip for ip, ts in self._history.items() if not ts or ts[-1] <= cutoff]
        for ip in stale:
            del self._history[ip]

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        path = request.url.path
        limit = getattr(request.app.state, "rate_limit_per_minute", None)
        if limit is None:
            limit = self.limit

        if path in self._exempt_paths or limit <= 0:
            return await call_next(request)

        client_ip = self.client_ip(request)

        now = time.monotonic()
        cutoff = now - self.window_seconds

        with self._lock:
            if len(self._history) >= self.MAX_TRACKED_CLIENTS:
                self._evict_stale(cutoff)
            timestamps = self._history.get(client_ip, [])
            valid = [t for t in timestamps if t > cutoff]

            if len(valid) >= limit:
                self._history[client_ip] = valid
                req_id = resolve_request_id(request)
                return JSONResponse(
                    status_code=429,
                    headers={
                        "Retry-After": "60",
                        "X-RateLimit-Limit": str(limit),
                        "X-RateLimit-Remaining": "0",
                        "X-RateLimit-Reset": str(int(time.time() + (valid[0] + self.window_seconds - now))),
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

            valid.append(now)
            self._history[client_ip] = valid
            remaining = max(0, limit - len(valid))

        response = await call_next(request)
        response.headers["X-RateLimit-Limit"] = str(limit)
        response.headers["X-RateLimit-Remaining"] = str(remaining)
        return response


class ETagCacheMiddleware(BaseHTTPMiddleware):
    """
    Attaches ETag and Cache-Control headers to read-only GET endpoints.

    Derives ETags deterministically from active artifact version and request query parameters.
    Returns 304 Not Modified when client's If-None-Match matches the current active artifact ETag.
    """

    def _get_active_version(self) -> Optional[str]:
        """The version the engine serves now (not cached here: the engine can be reloaded)."""
        try:
            from app.services.query_engine import CatalogQueryEngine

            return CatalogQueryEngine.get_instance().active_version
        except Exception:  # noqa: BLE001 - logged at debug with traceback; runs on every request
            # Runs on every request: the probes report an engine failure, so this only logs at debug level.
            logger.debug("ETag: query engine unavailable", exc_info=True)
            return None

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        # Only apply caching headers to read-only GET and HEAD requests
        if request.method not in ("GET", "HEAD"):
            return await call_next(request)

        path = request.url.path
        # Exclude dynamic monitoring probes and docs
        if path in PROBE_AND_DOC_PATHS:
            return await call_next(request)
        if path.startswith(DYNAMIC_PATH_PREFIXES):
            response = await call_next(request)
            response.headers["Cache-Control"] = "no-store"
            return response

        active_version = self._get_active_version()
        if not active_version:  # nothing to derive an ETag from: do not cache
            return await call_next(request)
        etag_seed = f"{RESPONSE_REVISION}:{active_version}:{path}:{request.url.query}"
        digest = hashlib.sha256(etag_seed.encode("utf-8")).hexdigest()[:16]
        etag = f'W/"{active_version}-{digest}"'

        # Conditional request check (If-None-Match)
        client_etag = request.headers.get("if-none-match")
        if client_etag and client_etag.strip() == etag:
            req_id = resolve_request_id(request)
            headers = {
                "ETag": etag,
                "Cache-Control": "public, max-age=3600, must-revalidate",
                "X-Request-ID": req_id,
            }
            return Response(status_code=304, headers=headers)

        response = await call_next(request)

        # On successful response, inject ETag and Cache-Control
        if response.status_code == 200:
            response.headers["ETag"] = etag
            response.headers["Cache-Control"] = "public, max-age=3600, must-revalidate"

        return response

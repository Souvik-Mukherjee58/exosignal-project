"""Rate limiting per client IP (docs/design/d1-rate-limiting.md), moved from app/observability.py unchanged."""

import threading
import time
from typing import Dict, List

from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp

from app.log_context import resolve_request_id
from app.probe_paths import PROBE_AND_DOC_PATHS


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

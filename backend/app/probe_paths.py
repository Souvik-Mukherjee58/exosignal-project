"""Paths that are never rate limited and never cached: monitoring probes and the API documentation."""

# Monitoring probes and documentation: never rate limited, never cached.
PROBE_AND_DOC_PATHS = frozenset(
    {"/health", "/ready", "/metrics", "/api/v1/health", "/api/v1/metrics", "/docs", "/redoc", "/openapi.json"}
)

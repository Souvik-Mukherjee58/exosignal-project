# ---- Stage 1: Build Stage ----
FROM python:3.11.11-slim AS builder

WORKDIR /build

# Install build dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc g++ libgomp1 \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir --require-hashes --prefix=/install -r requirements.txt


# ---- Stage 2: Production Runtime ----
FROM python:3.11.11-slim AS runtime

# libgomp required by LightGBM at runtime; curl for healthcheck
RUN apt-get update && apt-get install -y --no-install-recommends \
    libgomp1 curl \
    && rm -rf /var/lib/apt/lists/*

# Non-root user for security
RUN groupadd -r exosignal && useradd -r -g exosignal -d /app -s /sbin/nologin exosignal

WORKDIR /app

# Copy installed Python packages from builder
COPY --from=builder /install /usr/local

# Copy application source
COPY app/ ./app/
COPY data/ ./data/
COPY artifacts/ ./artifacts/

# The build fails unless the pointer names a complete version. This runs the resolver the app runs at startup, so
# the build checks exactly what startup checks (see docs/adr/0009-fail-closed-artifact-resolution.md).
RUN python -c "from app.artifacts import resolve_active_artifact; from app.config import resolve_artifacts_dir; a = resolve_active_artifact(resolve_artifacts_dir()); print('active artifact version:', a.version)"

# Set ownership to non-root user
RUN chown -R exosignal:exosignal /app

USER exosignal

# Environment defaults
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    EXOSIGNAL_ENV=production \
    PORT=8000 \
    CORS_ORIGINS='[]' \
    LOG_LEVEL=info \
    WORKERS=2

EXPOSE 8000

HEALTHCHECK --interval=15s --timeout=5s --start-period=10s --retries=3 \
    CMD curl -f http://localhost:${PORT:-8000}/ready || exit 1

# Uvicorn production server
CMD ["sh", "-c", "exec python -m uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --workers ${WORKERS:-2} --log-level ${LOG_LEVEL:-info}"]

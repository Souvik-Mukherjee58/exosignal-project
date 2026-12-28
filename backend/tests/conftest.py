"""Pytest configuration for backend test suite.

Points JWST_TARGETS_PATH to the verified test fixture so that algorithmic unit
tests (evaluation protocols, cross-validation, LTR model fitting, schema checks)
execute deterministically against known ground truth while the live reference catalog
(backend/data/reference/jwst_transmission_targets.csv) remains in its unreviewed state.
"""

import functools
import os
import shutil
import tempfile
import weakref
from pathlib import Path
from typing import Any, Iterator

import pytest

# Configure fixture reference before importing app modules
_fixture_ref = Path(__file__).resolve().parent / "fixtures" / "fixture_jwst_reference.csv"
if _fixture_ref.exists():
    os.environ["JWST_TARGETS_PATH"] = str(_fixture_ref)

# The latency benchmark endpoint is off by default (it lets any caller run up to 500 queries); the endpoint tests
# need it. Read at import, so it is set before the app is.
os.environ.setdefault("ENABLE_BENCHMARK_ENDPOINT", "true")

# CORS is closed by default, as in production. The tests that send an Origin header need these two origins allowed;
# the closed default itself is tested in test_deploy_hygiene.py, in a fresh interpreter without this variable.
os.environ.setdefault("CORS_ORIGINS", '["https://example.org", "https://example.test"]')

# The default rate-limit store is one file per port in the system temp directory, shared by every process on the
# machine: two test runs at once would count each other's requests. This session gets a file of its own.
_rate_limit_dir = tempfile.mkdtemp(prefix="exosignal-tests-")
os.environ.setdefault("RATE_LIMIT_STORE_PATH", str(Path(_rate_limit_dir) / "ratelimit.sqlite3"))

from app.config import settings  # noqa: E402
from app.ml import ground_truth  # noqa: E402

if _fixture_ref.exists():
    settings.JWST_TARGETS_PATH = _fixture_ref
    ground_truth.CONFIRMED_JWST_ATMOSPHERIC_TARGETS = ground_truth.get_verified_jwst_targets()


def pytest_sessionstart(session: pytest.Session) -> None:
    """Stop before collection when a committed catalog is a Git LFS pointer: test modules read it when imported."""
    from app.integrity import is_lfs_pointer

    artifacts = Path(__file__).resolve().parent.parent / "artifacts"
    pointers = [p.relative_to(artifacts).as_posix() for p in artifacts.glob("*/*.parquet") if is_lfs_pointer(p)]
    if pointers:
        raise pytest.UsageError(f"Git LFS pointers instead of data: {', '.join(pointers)}. Run 'git lfs pull'.")


# --- Rate-limit history per test ---------------------------------------------------------------------------
# All tests share one app, so one RateLimitingMiddleware instance counts the requests of the whole session, all
# from the client "testclient". A fast run puts more than its 120 requests/minute into one window, and unrelated
# tests get 429. Every instance is recorded when it is constructed (FastAPI builds the app's middleware lazily on
# the first request; this conftest is loaded before any request), so no framework internals are read. Before
# each test only the recorded request history is cleared: the limit, window, exemptions and client-address
# handling are unchanged, and tests that set their own limit (app.state.rate_limit_per_minute) keep working.
_RATE_LIMITERS: "weakref.WeakSet[Any]" = weakref.WeakSet()


def _record_rate_limiters() -> Any:
    from app.observability import RateLimitingMiddleware

    original_init = RateLimitingMiddleware.__init__

    @functools.wraps(original_init)
    def recording_init(self: Any, *args: Any, **kwargs: Any) -> None:
        original_init(self, *args, **kwargs)
        _RATE_LIMITERS.add(self)

    RateLimitingMiddleware.__init__ = recording_init
    return original_init


_original_rate_limiter_init = _record_rate_limiters()


def pytest_unconfigure(config: pytest.Config) -> None:
    from app.observability import RateLimitingMiddleware
    from app.rate_limit_store import SQLiteStore

    RateLimitingMiddleware.__init__ = _original_rate_limiter_init
    for limiter in list(_RATE_LIMITERS):
        if isinstance(limiter._shared, SQLiteStore):
            limiter._shared.close()  # Windows cannot delete an open file
    shutil.rmtree(_rate_limit_dir, ignore_errors=True)


@pytest.fixture(autouse=True)
def _fresh_rate_limit_history() -> Iterator[None]:
    """Each test starts with an empty request history in every rate limiter (and nothing else changes)."""
    for limiter in list(_RATE_LIMITERS):
        with limiter._lock:
            limiter._history.clear()
        if limiter._shared is not None and hasattr(limiter._shared, "sweep"):
            limiter._shared.sweep(float("inf"), 0.0)  # every recorded request, in the session's own file
    yield

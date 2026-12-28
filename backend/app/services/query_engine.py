"""In-process analytical query engine using DuckDB and Parquet.

Provides:
1. Zero-copy / in-process vectorized SQL execution over immutable Parquet artifacts.
2. Thread-safe concurrent read operations releasing Python's GIL.
3. Predicate pushdown for range queries, parametric filtering, and case-insensitive search.
4. Indexed in-memory analytical table (latency depends on the host; nothing is guaranteed).
5. Decoupled read-only serving architecture separating pipeline builds from API requests.
"""

import contextlib
import logging
import threading
import time
from contextvars import ContextVar
from pathlib import Path
from typing import Any, Dict, FrozenSet, Iterator, List, Optional, Tuple

import duckdb
import numpy as np

from app.artifacts import ActiveArtifact, resolve_active_artifact
from app.catalog_schema import CATALOG_SCHEMA, conform_catalog
from app.catalog_schema import REQUIRED_COLUMNS as _SCHEMA_REQUIRED
from app.config import resolve_artifacts_dir
from app.ml.pca_projection import project_catalog
from app.services.catalog_dashboard import CatalogDashboard
from app.services.catalog_queries import CatalogQueries
from app.services.catalog_sql import (
    _fetch_one,
)
from app.services.catalog_stats import CatalogStats

logger = logging.getLogger(__name__)

# Every column of the catalog schema is required (app/catalog_schema.py, docs/adr/0011).
REQUIRED_COLUMNS = frozenset(_SCHEMA_REQUIRED)


class CatalogQueryEngine(CatalogQueries, CatalogStats, CatalogDashboard):
    """
    Vectorized SQL query engine over the exoplanet Parquet catalog.

    Thread-safe singleton managing an in-process DuckDB analytical database.
    """

    _instance: Optional["CatalogQueryEngine"] = None
    _lock = threading.Lock()
    _reload_lock = threading.Lock()  # one reload at a time; readers never wait for it
    _users_lock = threading.Lock()  # guards _users and _retired; held for a few instructions only
    # The engine the current request started with (docs/design/d4-request-path.md); see pinned().
    _request_engine: ContextVar[Optional["CatalogQueryEngine"]] = ContextVar("request_engine", default=None)

    def __init__(self, artifacts_dir: Optional[str] = None, artifact: Optional[ActiveArtifact] = None):
        """Serve the version in `artifact` (resolved once by the caller), or the one the pointer names now."""
        self.artifacts_dir = artifact.version_dir.parent if artifact else resolve_artifacts_dir(artifacts_dir)
        # The engine needs only the catalog; the explainer asks this same version for its model, later.
        self.artifact: ActiveArtifact = artifact or resolve_active_artifact(
            self.artifacts_dir, require=("planets.parquet",)
        )
        self.active_version: Optional[str] = self.artifact.version
        self.parquet_path: Path = self.artifact.file("planets.parquet")
        self.conn: Optional[duckdb.DuckDBPyConnection] = None
        self._users = 0  # pinned() blocks using this engine now
        self._retired = False  # another version is served: close when the last user leaves
        self.columns: FrozenSet[str] = frozenset()
        self.manifest: Dict[str, Any] = {}
        self.precomputed_pca: Dict[str, Any] = {}
        self.precomputed_stats: Dict[str, Any] = {}
        self.ltr_feature_importance: Dict[str, Any] = {}
        self.benchmark_report: Dict[str, Any] = {}
        self._init_engine()

    @classmethod
    def get_instance(
        cls, artifacts_dir: Optional[str] = None, artifact: Optional[ActiveArtifact] = None
    ) -> "CatalogQueryEngine":
        """Thread-safe singleton accessor.

        A connection that was dropped is re-opened on the version this process started with, never on whatever the
        pointer says now: otherwise a dropped connection would be a hidden hot reload.

        Inside pinned(), it is the pinned engine, even if another version was loaded meanwhile.
        """
        pinned = cls._request_engine.get()
        if pinned is not None and pinned.conn is not None and artifacts_dir is None and artifact is None:
            return pinned
        with cls._lock:
            if cls._instance is None or cls._instance.conn is None:
                previous = cls._instance.artifact if cls._instance is not None and not artifacts_dir else None
                cls._instance = cls(artifacts_dir=artifacts_dir, artifact=artifact or previous)
            return cls._instance

    @classmethod
    @contextlib.contextmanager
    def pinned(cls) -> Iterator[None]:
        """Everything in this block (and in the threads it hands work to) uses one engine, so one version.

        It pins the engine that is already loaded and never loads one: with none, nothing is pinned.
        The last block to leave a replaced engine closes it (see _close_retired).
        """
        with cls._users_lock:
            engine = cls._request_engine.get() or cls._instance
            if engine is not None:
                engine._users += 1
        token = cls._request_engine.set(engine)
        try:
            yield
        finally:
            cls._request_engine.reset(token)
            if engine is not None:
                with cls._users_lock:
                    engine._users -= 1
                    last = engine._retired and engine._users == 0
                if last:
                    engine._close_retired()

    @classmethod
    def reload_instance(cls, artifacts_dir: Optional[str] = None) -> "CatalogQueryEngine":
        """Reload on the version the pointer names now (an explicit operator or test request).

        It resolves again and fails closed: a bad pointer raises ArtifactResolutionError and the current engine stays.
        """
        with cls._reload_lock:
            engine = cls(artifacts_dir=artifacts_dir)  # loads for a while: requests keep using the current one
            with cls._lock, cls._users_lock:
                old, cls._instance = cls._instance, engine
                idle = old is not None and old._users == 0
                if old is not None:
                    old._retired = True
            if old is not None and idle:
                old._close_retired()
            return engine

    def _close_retired(self) -> None:
        """Close a replaced engine's database now, in this call.

        Left to the garbage collector, the database was destroyed whenever the last reference went, on any request
        thread, and that aborted the process (docs/design/d4-request-path.md, "Closing the replaced engine").
        """
        try:
            self.close()
        except duckdb.Error:  # still used outside pinned(): leave it open rather than fail this request
            logger.warning("The replaced query engine (%s) could not be closed", self.active_version, exc_info=True)

    def _init_engine(self) -> None:
        """Initialize DuckDB in-memory database and create indexed catalog table."""
        logger.info(f"Initializing DuckDB Query Engine with artifact: {self.active_version} ({self.parquet_path})")

        # In-process thread-safe in-memory connection
        self.conn = duckdb.connect(database=":memory:")
        # Optimize DuckDB execution threads
        self.conn.execute("PRAGMA threads=4;")

        # Read once into Arrow (DuckDB's reader: an unreadable file stays a duckdb.Error, as before; its Arrow types
        # are those pyarrow reads, measured), check against the declared schema (CatalogSchemaError stops startup),
        # then build the table from the checked data: SQL only ever sees the schema's columns (docs/adr/0011).
        parquet_posix = self.parquet_path.as_posix()
        raw = self.conn.sql(f"SELECT * FROM read_parquet('{parquet_posix}')").to_arrow_table()
        catalog = conform_catalog(raw, str(self.active_version))
        self.conn.register("catalog_checked", catalog)
        self.conn.execute("CREATE TABLE planets AS SELECT * FROM catalog_checked;")
        self.conn.unregister("catalog_checked")
        self.columns = frozenset(CATALOG_SCHEMA.names)

        # Secondary indexes for the common filters
        # On priority_score, the canonical name of the ml_priority_score group, which the filters use; the index keeps
        # its name.
        self.conn.execute("CREATE INDEX IF NOT EXISTS idx_ml_priority ON planets(priority_score);")
        self.conn.execute("CREATE INDEX IF NOT EXISTS idx_heuristic_priority ON planets(target_priority_score);")
        self.conn.execute("CREATE INDEX IF NOT EXISTS idx_hz_status ON planets(hz_status);")

        row_count = _fetch_one(self.conn, "SELECT COUNT(*) FROM planets")[0]
        logger.info(f"DuckDB Query Engine ready. Loaded {row_count} planets into memory.")

        # Preload artifact JSONs into memory once at startup
        self.manifest = self._load_json_artifact("manifest.json")
        self.precomputed_pca = self._load_json_artifact("precomputed_pca.json")
        self.precomputed_stats = self._load_json_artifact("precomputed_stats.json")
        self.ltr_feature_importance = self._load_json_artifact("ltr_feature_importance.json")
        self.benchmark_report = self._load_json_artifact("benchmark_report.json") or self._load_json_artifact(
            "evaluation.json"
        )

    def _load_json_artifact(self, filename: str) -> Dict[str, Any]:
        """Load an optional JSON artifact from the active version directory only (no root-level fallback)."""
        import json

        v_file = self.artifact.version_dir / filename
        if v_file.exists():
            try:
                with open(v_file, "r", encoding="utf-8") as f:
                    return json.load(f)
            except (OSError, ValueError):  # unreadable or not JSON
                logger.warning("Failed to load %s", v_file, exc_info=True)
        return {}

    def get_precomputed_pca(self) -> Dict[str, Any]:
        """Return precomputed PCA projection from memory."""
        if not self.precomputed_pca:
            self.precomputed_pca = self._compute_pca_in_memory()
        return self.precomputed_pca

    def _compute_pca_in_memory(self) -> Dict[str, Any]:
        """The PCA projection, computed here only when the artifact has no precomputed_pca.json."""
        return project_catalog(self.get_cursor().execute("SELECT * FROM planets").df())

    def get_ltr_info(self) -> Dict[str, Any]:
        """Return LTR model metadata from in-memory manifest."""
        models_info = self.manifest.get("models", {})
        bench_info = self.manifest.get("benchmark", {})
        return {
            "artifact_version": self.active_version or "unknown",
            "model_name": models_info.get(
                "selected_production_model", models_info.get("ltr_model", "ltr_model.joblib")
            ),
            "algorithm": models_info.get(
                "production_algorithm",
                models_info.get("ltr_algorithm", "unknown (algorithm missing from manifest)"),
            ),
            "top_features": models_info.get("top_features", models_info.get("ltr_top_features", [])),
            "benchmark_leaderboard": bench_info.get("leaderboard", []),
        }

    def get_ltr_feature_importances(self) -> Dict[str, Any]:
        """Return ranked feature importances from in-memory preloaded artifact."""
        if self.ltr_feature_importance:
            return self.ltr_feature_importance
        return {"error": "LTR feature importance not available."}

    def get_benchmark_report(self, split: str = "test") -> Dict[str, Any]:
        """Return the preloaded benchmark report, and only for the split it was computed on."""
        if self.benchmark_report and self.benchmark_report.get("evaluation_split") == split:
            return self.benchmark_report
        return {"error": f"Evaluation benchmark report for split '{split}' not available."}

    def count_records(self) -> int:
        """Number of planets in the served catalog (one query, on a thread-local cursor)."""
        return int(_fetch_one(self.get_cursor(), "SELECT COUNT(*) FROM planets")[0])

    def get_cursor(self) -> duckdb.DuckDBPyConnection:
        """Get a thread-safe connection cursor for concurrent query execution."""
        if self.conn is None:
            raise RuntimeError("The query engine is closed")
        return self.conn.cursor()

    # ---------------------------------------------------------------------------
    # Analytical Query Operations
    # ---------------------------------------------------------------------------

    def benchmark_latency(self, iterations: int = 100) -> Dict[str, Any]:
        """
        Time a fixed set of queries, one after another, in this process.

        This is neither an HTTP measurement nor a concurrency test; see reports/LOADTEST.md for those.
        """
        cursor = self.get_cursor()
        latencies_ms = []

        query_templates: List[Tuple[str, List[Any]]] = [
            ("SELECT * FROM planets WHERE priority_score >= 80 LIMIT 20", []),
            ("SELECT * FROM planets WHERE lower(planet_name) LIKE '%toi%' LIMIT 20", []),
            ("SELECT * FROM planets WHERE hz_status = 'Inside HZ' ORDER BY priority_score DESC LIMIT 20", []),
            ("SELECT avg(priority_score), stddev(priority_score) FROM planets GROUP BY hz_status", []),
            ("SELECT * FROM planets WHERE planet_radius BETWEEN 0.8 AND 1.8 LIMIT 50", []),
        ]

        for i in range(iterations):
            sql, params = query_templates[i % len(query_templates)]
            start = time.perf_counter()
            _ = cursor.execute(sql, params).fetchall()
            elapsed_ms = (time.perf_counter() - start) * 1000.0
            latencies_ms.append(elapsed_ms)

        latencies_ms.sort()
        n = len(latencies_ms)
        return {
            "iterations": iterations,
            "engine": f"DuckDB {duckdb.__version__} (In-Memory Vectorized)",
            "catalog_records": _fetch_one(cursor, "SELECT COUNT(*) FROM planets")[0],
            "min_ms": round(float(latencies_ms[0]), 3),
            "max_ms": round(float(latencies_ms[-1]), 3),
            "mean_ms": round(float(np.mean(latencies_ms)), 3),
            "p50_ms": round(float(latencies_ms[int(n * 0.50)]), 3),
            "p95_ms": round(float(latencies_ms[int(n * 0.95)]), 3),
            "p99_ms": round(float(latencies_ms[int(n * 0.99)]), 3),
            "p95_below_10ms_in_this_run": bool(latencies_ms[int(n * 0.95)] < 10.0),
        }

    def close(self) -> None:
        """Close connection cleanly."""
        if self.conn:
            self.conn.close()
            self.conn = None
            logger.info("DuckDB Query Engine closed.")
        with CatalogQueryEngine._lock:
            if CatalogQueryEngine._instance is self:
                CatalogQueryEngine._instance = None

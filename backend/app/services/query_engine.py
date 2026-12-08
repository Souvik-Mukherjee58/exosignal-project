"""In-process analytical query engine using DuckDB and Parquet.

Provides:
1. Zero-copy / in-process vectorized SQL execution over immutable Parquet artifacts.
2. Thread-safe concurrent read operations releasing Python's GIL.
3. Predicate pushdown for range queries, parametric filtering, and case-insensitive search.
4. Indexed in-memory analytical table (latency depends on the host; nothing is guaranteed).
5. Decoupled read-only serving architecture separating pipeline builds from API requests.
"""

import logging
import threading
import time
from pathlib import Path
from typing import Any, Dict, FrozenSet, List, Optional, Tuple, cast

import duckdb
import numpy as np

from app.artifacts import ActiveArtifact, resolve_active_artifact
from app.catalog_schema import CATALOG_SCHEMA, conform_catalog
from app.catalog_schema import REQUIRED_COLUMNS as _SCHEMA_REQUIRED
from app.config import resolve_artifacts_dir
from app.ml.pca_projection import project_catalog

logger = logging.getLogger(__name__)

# Every column of the catalog schema is required (app/catalog_schema.py, docs/adr/0011).
REQUIRED_COLUMNS = frozenset(_SCHEMA_REQUIRED)

# The columns query_planets returns, every one present in every served catalog (the schema guarantees it). Both
# names of a duplicate group are returned: callers read either; filters and sorting use the canonical name.
_LISTING_COLUMNS = (
    "planet_name",
    "target_priority_score",
    "ml_priority_score",
    "ml_rank",
    "rank_delta",
    "planet_radius",
    "planet_mass",
    "orbital_period",
    "equilibrium_temperature",
    "distance",
    "hz_status",
    "anomaly_score",
    "discovery_method",
    "priority_score",
    "priority_rank",
    "heuristic_habitability_score",
    "is_transiting",
    "eligible_for_transmission",
    "exclusion_reason",
    "already_observed_jwst",
    "is_jwst_target",
    "tsm",
    "tsm_threshold",
    "kempton_size_class",
    "percentile_rank",
    "percentile_rank_string",
    "oof_ml_rank",
    "oof_priority_score",
    "unobserved_rank",
    "stellar_name",
    "semi_major_axis",
    "stellar_radius",
    "stellar_mass",
    "stellar_effective_temperature",
    "stellar_metallicity",
    "j_magnitude",
    "k_magnitude",
    "earth_similarity",
    "mass_source",
    "mass_is_estimated",
)


def _fetch_one(cursor: Any, sql: str) -> Tuple[Any, ...]:
    """Run a query that always returns exactly one row (an aggregate such as COUNT).

    No row means the engine is broken, not that there is no data, so it is an error rather than None.
    """
    row = cursor.execute(sql).fetchone()
    if row is None:
        raise RuntimeError(f"Query returned no row: {' '.join(sql.split())[:80]}")
    return cast(Tuple[Any, ...], row)


class CatalogQueryEngine:
    """
    Vectorized SQL query engine over the exoplanet Parquet catalog.

    Thread-safe singleton managing an in-process DuckDB analytical database.
    """

    _instance: Optional["CatalogQueryEngine"] = None
    _lock = threading.Lock()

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
        """
        with cls._lock:
            if cls._instance is None or cls._instance.conn is None:
                previous = cls._instance.artifact if cls._instance is not None and not artifacts_dir else None
                cls._instance = cls(artifacts_dir=artifacts_dir, artifact=artifact or previous)
            return cls._instance

    @classmethod
    def reload_instance(cls, artifacts_dir: Optional[str] = None) -> "CatalogQueryEngine":
        """Reload on the version the pointer names now (an explicit operator or test request).

        It resolves again and fails closed: a bad pointer raises ArtifactResolutionError and the current engine stays.
        """
        with cls._lock:
            cls._instance = cls(artifacts_dir=artifacts_dir)
            return cls._instance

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

    def query_planets(
        self,
        limit: int = 100,
        offset: int = 0,
        min_priority: float = 0.0,
        max_priority: float = 100.0,
        q: Optional[str] = None,
        hz_status: Optional[str] = None,
        sort_by: str = "heuristic",
        eligible_only: bool = False,
        exclude_observed: bool = False,
        size_class: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """
        Query exoplanets with predicate pushdown, parametric filters, and pagination.

        Uses parameterized SQL to guarantee SQL-injection safety.
        """
        cursor = self.get_cursor()

        # Filters and sorting use the canonical name of each duplicate group (app/catalog_schema.py): the duplicates
        # hold the same values, checked when the catalog loaded, so the rows and their order are those of either name.
        if sort_by == "heuristic":
            sort_order = "target_priority_score DESC"
            filter_col = "target_priority_score"
        elif sort_by == "ml":
            sort_order = "priority_rank ASC NULLS LAST"  # ineligible planets have a score but no rank
            filter_col = "priority_score"
        elif sort_by == "priority":
            filter_col = "priority_score"
            sort_order = "priority_rank ASC NULLS LAST"
        else:
            sort_order = "target_priority_score DESC"
            filter_col = "target_priority_score"

        where_clauses: List[str] = []
        params: List[Any] = []
        if sort_by == "heuristic" or min_priority > 0.0 or max_priority < 100.0:
            where_clauses += [f"{filter_col} >= ?", f"{filter_col} <= ?"]
            params += [float(min_priority), float(max_priority)]
            if sort_by in ("priority", "ml"):
                # A model score of an ineligible planet means nothing, so no score range can select it.
                where_clauses.append("eligible_for_transmission = true")

        if eligible_only:
            where_clauses.append("eligible_for_transmission = true")

        if exclude_observed:
            where_clauses.append("(already_observed_jwst IS NULL OR already_observed_jwst = false)")

        if size_class and size_class.strip():
            sc = size_class.strip().lower()
            if "terrestrial" in sc or "rocky" in sc:
                where_clauses.append("lower(kempton_size_class) = 'terrestrial'")
            elif "small" in sc:
                where_clauses.append("lower(kempton_size_class) = 'small sub-neptune'")
            elif "large" in sc:
                where_clauses.append("lower(kempton_size_class) = 'large sub-neptune'")
            elif "giant" in sc or "jovian" in sc:
                where_clauses.append(  # parenthesised: a bare OR would bypass every other filter
                    "(lower(kempton_size_class) LIKE '%giant%' OR lower(kempton_size_class) LIKE '%jovian%')"
                )
            else:
                where_clauses.append("contains(lower(kempton_size_class), ?)")
                params.append(sc)

        if q and q.strip():
            # contains() is a literal match: '%' and '_' in user input are not wildcards. A variant that is
            # empty after normalisation would match every row, so it is left out.
            clean_q = q.strip().lower()
            name_matches = ["contains(lower(planet_name), ?)"]
            params.append(clean_q)
            spaced = clean_q.replace("-", " ").strip()
            if spaced:
                name_matches.append("contains(replace(lower(planet_name), '-', ' '), ?)")
                params.append(spaced)
            compact = clean_q.replace("-", "").replace(" ", "")
            if compact:
                name_matches.append("contains(replace(replace(lower(planet_name), '-', ''), ' ', ''), ?)")
                params.append(compact)
            where_clauses.append("(" + " OR ".join(name_matches) + ")")

        if hz_status and hz_status.strip():
            where_clauses.append("lower(hz_status) = ?")
            params.append(hz_status.strip().lower())

        where_sql = " AND ".join(where_clauses) or "true"
        params.extend([int(limit), int(offset)])

        select_sql = ",\n                ".join(_LISTING_COLUMNS)
        sql = f"""
            SELECT
                {select_sql}
            FROM planets
            WHERE {where_sql}
            ORDER BY {sort_order}, planet_name ASC
            LIMIT ? OFFSET ?
        """

        df = cursor.execute(sql, params).df()
        return df.to_dict(orient="records")

    def get_planet_by_name(self, planet_name: str) -> Optional[Dict[str, Any]]:
        """
        Retrieve complete details for a single planet using exact case-insensitive match.
        """
        if not planet_name or not planet_name.strip():
            return None

        cursor = self.get_cursor()
        clean = planet_name.strip()
        sql = """
            SELECT *
            FROM planets
            WHERE lower(trim(planet_name)) = lower(trim(?))
               OR replace(lower(trim(planet_name)), '-', ' ') = replace(lower(trim(?)), '-', ' ')
               OR replace(replace(lower(trim(planet_name)), '-', ''), ' ', '') = replace(replace(lower(trim(?)), '-', ''), ' ', '')
            LIMIT 1
        """
        df = cursor.execute(sql, [clean, clean, clean]).df()
        if df.empty:
            return None
        return df.iloc[0].to_dict()

    def get_top_targets(
        self, limit: int = 10, min_priority: float = 0.0, sort_by: str = "priority", exclude_observed: bool = True
    ) -> List[Dict[str, Any]]:
        """Retrieve highest-ranked targets above priority threshold (eligible unobserved planets only by default)."""
        return self.query_planets(
            limit=limit,
            offset=0,
            min_priority=min_priority,
            sort_by=sort_by,
            eligible_only=True,
            exclude_observed=exclude_observed,
        )

    def get_known_jwst_targets(self) -> List[Dict[str, Any]]:
        """Planets labelled as JWST targets in the artifact (unverified labels), by out-of-fold rank."""
        cursor = self.get_cursor()
        # priority_rank is the canonical name of the oof_ml_rank group (equal values, checked at load).
        sql = """
            SELECT *
            FROM planets
            WHERE (already_observed_jwst = true)
            ORDER BY priority_rank ASC NULLS LAST, priority_score DESC, planet_name ASC
        """
        df = cursor.execute(sql).df()
        return df.to_dict(orient="records")

    def get_recommendations(
        self, limit: int = 25, offset: int = 0, exclude_observed: bool = True, size_class: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        """Retrieve candidate recommendations filtered by observation status and size class."""
        return self.query_planets(
            limit=limit,
            offset=offset,
            min_priority=0.0,
            sort_by="priority",
            eligible_only=True,
            exclude_observed=exclude_observed,
            size_class=size_class,
        )

    def get_analysis_stats(self) -> Dict[str, Any]:
        """
        Compute population-level statistical aggregates in a single vectorized SQL pass.
        """
        cursor = self.get_cursor()

        # Score distribution
        score_stats = _fetch_one(
            cursor,
            """
            SELECT
                COUNT(*) as total_planets,
                min(target_priority_score) as min_score,
                max(target_priority_score) as max_score,
                avg(target_priority_score) as mean_score,
                median(target_priority_score) as median_score,
                stddev_pop(target_priority_score) as std_score,
                min(anomaly_score) as min_anomaly,
                max(anomaly_score) as max_anomaly,
                avg(anomaly_score) as mean_anomaly,
                median(anomaly_score) as median_anomaly
            FROM planets
        """,
        )

        # Empirical histogram bins (0-20, 20-40, 40-60, 60-80, 80-100)
        hist_rows = cursor.execute("""
            SELECT
                CASE
                    WHEN target_priority_score < 20 THEN '0-20'
                    WHEN target_priority_score < 40 THEN '20-40'
                    WHEN target_priority_score < 60 THEN '40-60'
                    WHEN target_priority_score < 80 THEN '60-80'
                    ELSE '80-100'
                END as score_bin,
                COUNT(*) as count
            FROM planets
            GROUP BY 1
            ORDER BY 1
        """).fetchall()
        bin_map = {r[0]: r[1] for r in hist_rows}
        standard_bins = ["0-20", "20-40", "40-60", "60-80", "80-100"]
        priority_histogram = [{"range": b, "count": bin_map.get(b, 0)} for b in standard_bins]

        # Habitable zone breakdown
        hz_rows = cursor.execute("""
            SELECT hz_status, COUNT(*) as count
            FROM planets
            GROUP BY hz_status
            ORDER BY count DESC, hz_status
        """).fetchall()
        hz_distribution = {r[0]: r[1] for r in hz_rows if r[0] is not None}

        # Discovery method breakdown
        disc_rows = cursor.execute("""
            SELECT discovery_method, COUNT(*) as count
            FROM planets
            WHERE discovery_method IS NOT NULL
            GROUP BY discovery_method
            ORDER BY count DESC, discovery_method
        """).fetchall()
        discovery_distribution = {r[0]: r[1] for r in disc_rows}

        return {
            "total_planets": int(score_stats[0]),
            "score_distribution": {
                "min": round(float(score_stats[1]), 1),
                "max": round(float(score_stats[2]), 1),
                "mean": round(float(score_stats[3]), 1),
                "median": round(float(score_stats[4]), 1),
                "std": round(float(score_stats[5]), 1),
            },
            "priority_histogram": priority_histogram,
            "anomaly_distribution": {
                "min": round(float(score_stats[6]), 3),
                "max": round(float(score_stats[7]), 3),
                "mean": round(float(score_stats[8]), 3),
                "median": round(float(score_stats[9]), 3),
            },
            "hz_distribution": hz_distribution,
            "discovery_method_distribution": discovery_distribution,
        }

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

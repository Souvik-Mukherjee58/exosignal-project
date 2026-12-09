"""Population statistics of the served catalog (moved from app.services.query_engine)."""

from typing import TYPE_CHECKING, Any, Dict

import duckdb

from app.services.catalog_sql import (  # moved to app.services.catalog_sql; re-exported here, callers unchanged
    _LISTING_COLUMNS as _LISTING_COLUMNS,
)
from app.services.catalog_sql import (
    _fetch_one as _fetch_one,
)


class CatalogStats:
    """CatalogQueryEngine's population statistics, moved verbatim; CatalogQueryEngine inherits them."""

    if TYPE_CHECKING:  # provided by the subclass; declared for the type checker only

        def get_cursor(self) -> duckdb.DuckDBPyConnection: ...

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

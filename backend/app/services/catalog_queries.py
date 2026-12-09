"""The catalog engine's row queries: listing, search, detail, top targets, known targets, recommendations (moved from query_engine)."""

from typing import TYPE_CHECKING, Any, Dict, List, Optional

import duckdb

from app.services.catalog_sql import (  # moved to app.services.catalog_sql; re-exported here, callers unchanged
    _LISTING_COLUMNS as _LISTING_COLUMNS,
)
from app.services.catalog_sql import (
    _fetch_one as _fetch_one,
)


class CatalogQueries:
    """CatalogQueryEngine's row queries, moved verbatim; CatalogQueryEngine inherits them."""

    if TYPE_CHECKING:  # provided by the subclass; declared for the type checker only

        def get_cursor(self) -> duckdb.DuckDBPyConnection: ...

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

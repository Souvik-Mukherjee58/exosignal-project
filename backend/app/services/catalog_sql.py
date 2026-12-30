"""SQL helpers shared by the catalog engine's query and statistics methods (moved from app.services.query_engine)."""

from typing import Any, Tuple, cast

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
    "hz_extrapolated",
)


def _fetch_one(cursor: Any, sql: str) -> Tuple[Any, ...]:
    """Run a query that always returns exactly one row (an aggregate such as COUNT).

    No row means the engine is broken, not that there is no data, so it is an error rather than None.
    """
    row = cursor.execute(sql).fetchone()
    if row is None:
        raise RuntimeError(f"Query returned no row: {' '.join(sql.split())[:80]}")
    return cast(Tuple[Any, ...], row)

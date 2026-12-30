"""Planet catalog endpoints: listing, detail, top targets, known JWST targets and recommendations."""

import logging
from typing import List, Optional

from fastapi import APIRouter, HTTPException, Query, status

from app.api.mappers import (
    _clean_val,
    _flag_or_none,
    _float_or_none,
    _mass_is_estimated,
    _observed,
    _row_to_planet_detail_response,
    _row_to_planet_response,
    rank_for_response,
)
from app.api.schemas import PlanetDetailResponse, PlanetResponse, RecommendationResponse
from app.ml.explainability import SHAPExplainer
from app.ml.model_consistency import ExplanationsUnavailable
from app.services.query_engine import CatalogQueryEngine

logger = logging.getLogger(__name__)

router = APIRouter()


@router.get("/planets", response_model=List[PlanetResponse])
def get_planets(
    limit: int = Query(100, ge=1, le=500, description="Maximum number of planets to return"),
    offset: int = Query(0, ge=0, le=1_000_000, description="Number of planets to skip"),
    min_priority: float = Query(0.0, ge=0.0, le=100.0, description="Minimum priority score filter"),
    max_priority: float = Query(100.0, ge=0.0, le=100.0, description="Maximum priority score filter"),
    q: Optional[str] = Query(None, max_length=100, description="Planet name substring (literal, no wildcards)"),
    hz_status: Optional[str] = Query(
        None,
        description="Filter by habitable zone status "
        "(Inside HZ, Near HZ, Outside HZ, Outside model range, Insufficient data)",
    ),
    sort_by: str = Query(
        "priority",
        pattern="^(priority|heuristic|ml)$",
        description="Ranking scheme: 'priority' (default, Supervised ML) or 'heuristic'",
    ),
) -> List[PlanetResponse]:
    """
    Get list of exoplanets with priority scores via vectorized DuckDB engine.

    Executes parameterized SQL with predicate pushdown over Parquet storage.
    """
    if min_priority > max_priority:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"min_priority ({min_priority}) cannot be greater than max_priority ({max_priority})",
        )

    engine = CatalogQueryEngine.get_instance()
    planets = engine.query_planets(
        limit=limit,
        offset=offset,
        min_priority=min_priority,
        max_priority=max_priority,
        q=q,
        hz_status=hz_status,
        sort_by=sort_by,
    )
    return [_row_to_planet_response(p) for p in planets]


@router.get("/planets/{planet_name}", response_model=PlanetDetailResponse)
def get_planet_details(planet_name: str) -> PlanetDetailResponse:
    """
    Get detailed information for a specific exoplanet via DuckDB.

    Case-insensitive exact match (hyphens and spaces are interchangeable).
    """
    if not planet_name or len(planet_name.strip()) == 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Planet name cannot be empty")

    engine = CatalogQueryEngine.get_instance()
    planet_row = engine.get_planet_by_name(planet_name)

    if planet_row is None:
        logger.warning(f"Planet not found: {planet_name}")
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=f"Planet '{planet_name}' not found in the dataset"
        )

    return _row_to_planet_detail_response(planet_row)


@router.get("/top-targets", response_model=List[PlanetResponse])
def get_top_targets(
    limit: int = Query(10, ge=1, le=500, description="Maximum number of top targets to return"),
    min_priority: float = Query(0.0, ge=0.0, le=100.0, description="Minimum priority score threshold"),
    sort_by: str = Query(
        "priority",
        pattern="^(priority|heuristic|ml)$",
        description="Ranking scheme: 'priority' (default, Supervised ML) or 'heuristic'",
    ),
    exclude_observed: bool = Query(
        True, description="Exclude planets already in an approved JWST transmission program"
    ),
) -> List[PlanetResponse]:
    """
    Get top priority targets via vectorized DuckDB index scan.
    Main ranking defaults to unobserved candidate targets only.
    """
    engine = CatalogQueryEngine.get_instance()
    targets = engine.get_top_targets(
        limit=limit, min_priority=min_priority, sort_by=sort_by, exclude_observed=exclude_observed
    )
    return [_row_to_planet_response(t) for t in targets]


@router.get("/validation/known-targets", response_model=List[PlanetResponse])
def get_known_jwst_targets() -> List[PlanetResponse]:
    """
    Validation view: where planets labelled as JWST targets land, using out-of-fold ranks only.

    The labels are not human-verified (see reports/LABEL_REVIEW.md).
    """
    engine = CatalogQueryEngine.get_instance()
    planets = engine.get_known_jwst_targets()
    return [_row_to_planet_response(p) for p in planets]


@router.get("/recommendations", response_model=List[RecommendationResponse])
def get_recommendations(
    exclude_observed: bool = Query(True, description="Exclude planets already observed by JWST"),
    size_class: Optional[str] = Query(
        None, description="Filter by size class: terrestrial, small_sub_neptune, large_sub_neptune, gas_giant"
    ),
    limit: int = Query(25, ge=1, le=100, description="Maximum recommendations to return"),
    offset: int = Query(0, ge=0, le=1_000_000, description="Offset for pagination"),
) -> List[RecommendationResponse]:
    """
    Get prioritized target recommendations with plain-English scientific justifications.
    Filters out already-observed JWST targets by default and supports size class sub-filtering.
    """
    engine = CatalogQueryEngine.get_instance()
    planets = engine.get_recommendations(
        limit=limit, offset=offset, exclude_observed=exclude_observed, size_class=size_class
    )
    try:
        explainer: Optional[SHAPExplainer] = SHAPExplainer.get_instance()
    except ExplanationsUnavailable:
        explainer = None  # logged at startup; the recommendations are served without reasons
    from app.ml.explainability import get_plain_english_reasons_for_planet

    results = []
    for idx, p in enumerate(planets):
        known_rank = rank_for_response(p, include_observed=not exclude_observed)
        rank = known_rank if known_rank is not None else offset + idx + 1
        score = _float_or_none(p.get("priority_score"))
        if score is None:
            continue  # eligible planets always have one; never substitute another quantity
        tsm_val = _clean_val(p.get("tsm"))
        thresh_val = _clean_val(p.get("tsm_threshold"))
        ratio = round(tsm_val / thresh_val, 2) if (tsm_val is not None and thresh_val and thresh_val > 0) else None

        # Generate top 3 SHAP drivers in plain English
        try:
            reasons = [] if explainer is None else get_plain_english_reasons_for_planet(p, explainer=explainer)
        except Exception:  # noqa: BLE001 - logged with traceback; the recommendation is still served
            # The recommendation stays useful without its reasons, but the failure must be visible.
            logger.warning("Explanation reasons unavailable for %s", p.get("planet_name"), exc_info=True)
            reasons = []

        results.append(
            RecommendationResponse(
                planet_name=p.get("planet_name", ""),
                rank=rank,
                priority_score=score,
                percentile_rank=_clean_val(p.get("percentile_rank")),
                percentile_rank_string=_clean_val(p.get("percentile_rank_string")),
                tsm=tsm_val,
                tsm_threshold=thresh_val,
                kempton_size_class=_clean_val(p.get("kempton_size_class")),
                tsm_ratio=ratio,
                already_observed_jwst=bool(_observed(p)),
                reasons=reasons,
                planet_radius=_clean_val(p.get("planet_radius")),
                planet_mass=_clean_val(p.get("planet_mass")),
                orbital_period=_clean_val(p.get("orbital_period")),
                equilibrium_temperature=_clean_val(p.get("equilibrium_temperature")),
                distance=_clean_val(p.get("distance")),
                stellar_name=_clean_val(p.get("stellar_name")),
                hz_status=_clean_val(p.get("hz_status")),
                hz_extrapolated=_flag_or_none(p.get("hz_extrapolated")),
                anomaly_score=_clean_val(p.get("anomaly_score")),
                is_jwst_target=bool(_observed(p)),
                mass_is_estimated=_mass_is_estimated(p),
            )
        )
    return results

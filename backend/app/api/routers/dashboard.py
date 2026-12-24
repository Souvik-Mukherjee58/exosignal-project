"""Discovery-dashboard endpoints: summary, census scatter, host-star H-R diagram and habitable-zone calculator."""

import logging

from fastapi import APIRouter, HTTPException, status

from app.api.dashboard_schemas import (
    CensusResponse,
    DashboardSummaryResponse,
    HabitableZoneResponse,
    HostStarsResponse,
)
from app.services.query_engine import CatalogQueryEngine

logger = logging.getLogger(__name__)

router = APIRouter()


@router.get("/dashboard/summary", response_model=DashboardSummaryResponse)
def get_dashboard_summary() -> DashboardSummaryResponse:
    """Totals, discovery-method counts, planet-type counts and the latest year's discoveries."""
    return DashboardSummaryResponse(**CatalogQueryEngine.get_instance().get_dashboard_summary())


@router.get("/dashboard/census", response_model=CensusResponse)
def get_census() -> CensusResponse:
    """Mass and orbital period of every planet that has both, with method and discovery year."""
    return CensusResponse(**CatalogQueryEngine.get_instance().get_census_points())


@router.get("/dashboard/host-stars", response_model=HostStarsResponse)
def get_host_stars() -> HostStarsResponse:
    """Effective temperature and luminosity of every host star that has both (an H-R diagram)."""
    return HostStarsResponse(**CatalogQueryEngine.get_instance().get_host_stars())


@router.get("/dashboard/habitable-zone/{planet_name}", response_model=HabitableZoneResponse)
def get_habitable_zone(planet_name: str) -> HabitableZoneResponse:
    """Habitable-zone edges of the planet's host star, and the planet's orbit, for the Goldilocks calculator."""
    if not planet_name.strip():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Planet name cannot be empty")
    result = CatalogQueryEngine.get_instance().get_habitable_zone(planet_name)
    if result is None:
        logger.warning("Planet not found for habitable zone: %s", planet_name)
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=f"Planet '{planet_name}' not found in the dataset"
        )
    return HabitableZoneResponse(**result)

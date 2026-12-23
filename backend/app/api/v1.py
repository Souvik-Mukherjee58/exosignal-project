"""API v1: assembles the /api/v1 router from the routers in app/api/routers.

Models live in app.api.schemas, row-to-response conversion in app.api.mappers. main.py mounts `router` here.
"""

from fastapi import APIRouter

# Re-exported for backward compatibility: code and tests import these names from app.api.v1.
from app.api.mappers import _row_to_planet_response
from app.api.routers import analysis, dashboard, explain, models, planets, system
from app.api.schemas import (
    AnalysisResponse,
    AnomalyPCAResponse,
    ComparisonExplanationResponse,
    MethodologyWeightsResponse,
    PlanetDetailResponse,
    PlanetExplanationResponse,
    PlanetResponse,
    RecommendationResponse,
)

__all__ = [
    "AnalysisResponse",
    "AnomalyPCAResponse",
    "ComparisonExplanationResponse",
    "MethodologyWeightsResponse",
    "PlanetDetailResponse",
    "PlanetExplanationResponse",
    "PlanetResponse",
    "RecommendationResponse",
    "_row_to_planet_response",
    "router",
]

router = APIRouter()

# Registration order matters: explain.py holds /planets/compare-explain, which has to be registered before
# planets.py's /planets/{planet_name} so a planet name can never shadow it.
for _module in (explain, planets, analysis, dashboard, system, models):
    router.include_router(_module.router)

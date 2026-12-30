"""Response models of the discovery-dashboard endpoints (app/api/routers/dashboard.py)."""

from typing import List, Optional, Union

from pydantic import BaseModel, Field

from app.api.schemas import HZ_EXTRAPOLATED


class MethodCount(BaseModel):
    method: str = Field(..., description="Discovery method as the NASA Exoplanet Archive names it")
    count: int = Field(..., ge=0)


class PlanetTypeCount(BaseModel):
    type: str = Field(..., description="Size class by radius, else by mass; 'Unknown' when neither is known")
    count: int = Field(..., ge=0)


class SpotlightPlanet(BaseModel):
    planet_name: str
    discovery_year: Optional[int] = None
    discovery_method: Optional[str] = None
    planet_type: str
    planet_radius: Optional[float] = Field(None, description="Earth radii")
    planet_mass: Optional[float] = Field(None, description="Earth masses")
    orbital_period: Optional[float] = Field(None, description="Days")
    equilibrium_temperature: Optional[float] = Field(None, description="Kelvin")
    stellar_name: Optional[str] = None
    distance: Optional[float] = Field(None, description="Parsecs")


class DashboardSummaryResponse(BaseModel):
    total_planets: int = Field(..., ge=0)
    latest_year: Optional[int] = Field(None, description="Most recent discovery year in the catalog")
    methods: List[MethodCount]
    planet_types: List[PlanetTypeCount]
    spotlight: List[SpotlightPlanet] = Field(..., description="Planets of the latest discovery year, by name")


Cell = Union[str, float, int, None]


class CensusResponse(BaseModel):
    fields: List[str] = Field(..., description="Names of the values in each point, in order")
    points: List[List[Cell]] = Field(..., description="One row per planet with a positive mass and period")
    first_year: Optional[int] = None
    last_year: Optional[int] = None


class HostStarsResponse(BaseModel):
    fields: List[str] = Field(..., description="Names of the values in each star, in order")
    stars: List[List[Cell]] = Field(..., description="One row per host star with a temperature and luminosity")


class HabitableZoneEdges(BaseModel):
    recent_venus: float = Field(..., description="Optimistic inner edge, AU")
    runaway_greenhouse: float = Field(..., description="Conservative inner edge, AU")
    maximum_greenhouse: float = Field(..., description="Conservative outer edge, AU")
    early_mars: float = Field(..., description="Optimistic outer edge, AU")


class HabitableZoneResponse(BaseModel):
    planet_name: str
    stellar_name: Optional[str] = None
    stellar_effective_temperature: Optional[float] = Field(None, description="Kelvin")
    stellar_luminosity: Optional[float] = Field(None, description="Solar luminosities")
    semi_major_axis: Optional[float] = Field(None, description="AU")
    hz_status: Optional[str] = None
    hz_extrapolated: Optional[bool] = Field(None, description=HZ_EXTRAPOLATED)
    edges_au: Optional[HabitableZoneEdges] = Field(
        None,
        description="Kopparapu et al. (2014) edges for 1 Earth mass; null when the star is outside the fit "
        "(2600-7200 K), also when hz_status is extrapolated, or lacks data",
    )

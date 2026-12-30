"""Pydantic request and response models for the v1 API."""

from typing import Dict, List, Optional

from pydantic import BaseModel, Field

HZ_EXTRAPOLATED = (
    "True when the star's temperature is outside the 2600-7200 K the habitable-zone model was fitted for: hz_status is then "
    "the same at the star's temperature and at the nearest end of that range, or it is 'Outside model range'. Null when the "
    "artifact does not record it"
)


class PlanetResponse(BaseModel):
    planet_name: str = Field(..., description="Name of the exoplanet")
    priority_score: Optional[float] = Field(
        None, ge=0.0, le=100.0, description="Ranking score (0-100); not a probability"
    )
    priority_rank: Optional[int] = Field(
        None, ge=1, description="Rank among eligible planets (1 = top target; None for ineligible)"
    )
    heuristic_habitability_score: Optional[float] = Field(
        None, ge=0.0, le=100.0, description="Heuristic habitability score (0-100)"
    )
    target_priority_score: Optional[float] = Field(
        None, ge=0.0, le=100.0, description="Heuristic composite score (0-100); None when it is not available"
    )
    ml_priority_score: Optional[float] = Field(
        None, ge=0.0, le=100.0, description="Supervised ranking score (0-100); not a probability"
    )
    ml_rank: Optional[int] = Field(None, ge=1, description="Rank under the supervised ranking model")
    rank_delta: Optional[int] = Field(
        None, description="Rank shift between heuristic and ML (positive = ML ranks higher)"
    )
    planet_radius: Optional[float] = Field(None, description="Planet radius in Earth radii")
    planet_mass: Optional[float] = Field(None, description="Planet mass in Earth masses")
    orbital_period: Optional[float] = Field(None, description="Orbital period in days")
    equilibrium_temperature: Optional[float] = Field(None, description="Equilibrium temperature in Kelvin")
    distance: Optional[float] = Field(None, description="Distance to star system in parsecs")
    hz_status: Optional[str] = Field(
        None,
        description="Habitable zone status: Inside HZ, Near HZ, Outside HZ, Outside model range (the star's "
        "temperature is outside the 2600-7200 K the model was fitted for, and extrapolating changes the status) or "
        "Insufficient data",
    )
    hz_extrapolated: Optional[bool] = Field(None, description=HZ_EXTRAPOLATED)
    anomaly_score: Optional[float] = Field(
        None,
        ge=0.0,
        le=1.0,
        description="Statistical outlier score (0-1), exploratory; not evidence of anything artificial",
    )
    discovery_method: Optional[str] = Field(None, description="Discovery method")
    is_transiting: Optional[bool] = Field(None, description="Whether the planet transits its host star")
    eligible_for_transmission: Optional[bool] = Field(None, description="Eligibility for transmission spectroscopy")
    exclusion_reason: Optional[str] = Field(None, description="Exclusion reason if ineligible")
    already_observed_jwst: Optional[bool] = Field(
        None, description="Labelled as observed by JWST (labels not human-verified)"
    )
    tsm: Optional[float] = Field(None, description="Transmission Spectroscopy Metric")
    tsm_threshold: Optional[float] = Field(None, description="Kempton et al. (2018) size-class threshold")
    kempton_size_class: Optional[str] = Field(None, description="Kempton et al. (2018) physical regime")
    percentile_rank: Optional[float] = Field(None, description="Percentile rank (0-100%, lower is higher priority)")
    percentile_rank_string: Optional[str] = Field(
        None, description="Human-readable percentile rank ('Top X.X% of 4,643 eligible planets')"
    )
    oof_ml_rank: Optional[int] = Field(None, description="Out-of-fold global model rank")
    oof_priority_score: Optional[float] = Field(None, description="Out-of-fold cross-validated priority score")
    unobserved_rank: Optional[int] = Field(None, description="Rank among unobserved candidates")
    is_jwst_target: Optional[bool] = Field(
        None, description="Labelled as a JWST target in the artifact (labels not human-verified)"
    )
    mass_is_estimated: Optional[bool] = Field(
        None, description="True if the mass is estimated from a mass-radius relation; None if provenance unknown"
    )
    mass_source: Optional[str] = Field(
        None,
        description="measured | archive_mr_relation | chen_kipping_2017 | unknown_provenance | unavailable",
    )


class PlanetDetailResponse(PlanetResponse):
    priority_components: dict = Field(..., description="Breakdown of priority score components")
    stellar_effective_temperature: Optional[float] = Field(None, description="Stellar effective temperature in Kelvin")
    stellar_radius: Optional[float] = Field(None, description="Stellar radius in solar radii")
    stellar_mass: Optional[float] = Field(None, description="Stellar mass in solar masses")
    stellar_metallicity: Optional[float] = Field(None, description="Stellar metallicity")
    stellar_name: Optional[str] = Field(None, description="Name of host star")
    semi_major_axis: Optional[float] = Field(None, description="Orbital semi-major axis in AU")
    earth_similarity: Optional[float] = Field(None, ge=0.0, le=1.0, description="Earth similarity index (0-1)")
    observational_accessibility: Optional[float] = Field(
        None, ge=0.0, le=1.0, description="Observational accessibility (0-1)"
    )
    data_quality: Optional[float] = Field(None, ge=0.0, le=1.0, description="Data quality score (0-1)")


class RecommendationResponse(BaseModel):
    planet_name: str = Field(..., description="Name of the exoplanet")
    rank: int = Field(..., description="Recommendation priority rank")
    priority_score: float = Field(..., description="Priority score")
    percentile_rank: Optional[float] = Field(None, description="Percentile rank number")
    percentile_rank_string: Optional[str] = Field(None, description="Percentile rank label")
    tsm: Optional[float] = Field(None, description="Transmission Spectroscopy Metric")
    tsm_threshold: Optional[float] = Field(None, description="Kempton recommended threshold")
    kempton_size_class: Optional[str] = Field(None, description="Size class regime")
    tsm_ratio: Optional[float] = Field(None, description="Ratio of TSM to threshold")
    already_observed_jwst: bool = Field(False, description="Labelled as observed by JWST (labels not human-verified)")
    reasons: List[str] = Field(default_factory=list, description="Top 3 SHAP drivers in plain English")
    planet_radius: Optional[float] = None
    planet_mass: Optional[float] = None
    orbital_period: Optional[float] = None
    equilibrium_temperature: Optional[float] = None
    distance: Optional[float] = None
    stellar_name: Optional[str] = None
    hz_status: Optional[str] = None
    hz_extrapolated: Optional[bool] = Field(None, description=HZ_EXTRAPOLATED)
    anomaly_score: Optional[float] = None
    is_jwst_target: Optional[bool] = None
    mass_is_estimated: Optional[bool] = None


class AnalysisResponse(BaseModel):
    total_planets: int = Field(..., ge=0, description="Total number of planets in dataset")
    score_distribution: dict = Field(..., description="Statistics of priority scores")
    priority_histogram: Optional[List[dict]] = Field(
        default=None, description="Actual histogram bins and counts for priority scores"
    )
    top_targets: List[PlanetResponse] = Field(..., description="Top priority targets")
    anomaly_distribution: dict = Field(..., description="Statistics of anomaly scores")
    hz_distribution: dict = Field(..., description="Distribution of habitable zone statuses")
    discovery_method_distribution: dict = Field(..., description="Distribution of discovery methods")


class AnomalyPCAResponse(BaseModel):
    planets: List[str] = Field(..., description="Planet names")
    pca_x: List[float] = Field(..., description="PCA x-coordinates")
    pca_y: List[float] = Field(..., description="PCA y-coordinates")
    anomaly_score: List[Optional[float]] = Field(..., description="Anomaly scores")
    target_priority_score: List[Optional[float]] = Field(..., description="Heuristic scores")
    hz_status: List[str] = Field(..., description="Habitable zone statuses")
    explained_variance: List[float] = Field(..., description="PCA explained variance ratios")
    feature_names: List[str] = Field(..., description="Feature names used in PCA")


class WaterfallItem(BaseModel):
    feature: str = Field(..., description="Machine learning feature identifier")
    display_name: str = Field(..., description="Human-readable physical feature title")
    description: str = Field(..., description="Physical domain description")
    raw_value: str = Field(..., description="Formatted physical value with units")
    shap_value: float = Field(..., description="Linear SHAP contribution in log-odds margin space (Δ log-odds)")
    score_impact: float = Field(..., description="Calibrated priority score impact (points)")
    direction: str = Field(..., description="'positive' driver or 'negative' barrier")
    abs_importance: float = Field(..., description="Absolute Linear SHAP magnitude (|Δ log-odds|)")


class MathematicalInvariants(BaseModel):
    base_margin: float = Field(..., description="Global expected baseline margin (w0 in log-odds)")
    sum_shap_margin: float = Field(..., description="Sum of all individual feature SHAP contributions (sum phi_i)")
    predicted_margin: float = Field(..., description="Model predicted margin / final logit (sum phi_i + w0)")
    reconstruction_error: float = Field(
        ..., description="Residual reconstruction error (|sum(phi) + base - predicted|)"
    )


class PlanetExplanationResponse(BaseModel):
    planet_name: str = Field(..., description="Exoplanet identifier")
    ml_priority_score: float = Field(
        ..., ge=0.0, le=100.0, description="Score of the production model that is explained"
    )
    served_priority_score: Optional[float] = Field(
        None, description="Score the catalog serves for this planet (out-of-fold for planets labelled as JWST targets)"
    )
    explains_served_score: Optional[bool] = Field(
        None, description="True when the explained score is the served score (within 0.01)"
    )
    base_score: float = Field(..., ge=0.0, le=100.0, description="Expected baseline score across population")
    score_delta_from_base: float = Field(..., description="Net score shift attributed to planetary features")
    citation: str = Field("Lundberg & Lee (2017, NeurIPS)", description="Theoretical attribution framework citation")
    base_logit: Optional[float] = Field(None, description="Base value margin in log-odds units")
    final_logit: Optional[float] = Field(None, description="Final predicted logit margin in log-odds units")
    converted_percentile: Optional[float] = Field(
        None, description="100 x sigmoid(logit): a ranking score, neither a percentile nor a calibrated probability"
    )
    mathematical_invariants: MathematicalInvariants = Field(..., description="Linear SHAP additive conservation proof")
    top_positive_drivers: List[WaterfallItem] = Field(..., description="Top 5 features elevating priority")
    top_negative_barriers: List[WaterfallItem] = Field(..., description="Top 5 features lowering priority")
    full_waterfall: List[WaterfallItem] = Field(..., description="All feature contributions ordered by absolute impact")


class DifferentialWaterfallItem(BaseModel):
    feature: str = Field(..., description="Feature identifier")
    display_name: str = Field(..., description="Human-readable physical title")
    planet_a_value: str = Field(..., description="Target A formatted physical value")
    planet_b_value: str = Field(..., description="Target B formatted physical value")
    diff_shap: float = Field(..., description="Delta Linear SHAP (phi_A - phi_B)")
    diff_score_impact: float = Field(..., description="Net score impact difference in points")
    advantage: str = Field(..., description="Favored target ('Planet A' or 'Planet B')")
    abs_diff: float = Field(..., description="Absolute differential magnitude")


class ComparisonExplanationResponse(BaseModel):
    planet_a: str = Field(..., description="First planet identifier")
    planet_b: str = Field(..., description="Second planet identifier")
    planet_a_score: float = Field(..., ge=0.0, le=100.0, description="Target A ML priority score")
    planet_b_score: float = Field(..., ge=0.0, le=100.0, description="Target B ML priority score")
    score_advantage: float = Field(..., description="Score difference (Target A - Target B)")
    primary_drivers_for_advantage: List[DifferentialWaterfallItem] = Field(
        ..., description="Top features favoring Target A"
    )
    primary_drivers_for_disadvantage: List[DifferentialWaterfallItem] = Field(
        ..., description="Top features favoring Target B"
    )
    differential_waterfall: List[DifferentialWaterfallItem] = Field(..., description="All differential attributions")


class MethodologyWeightsResponse(BaseModel):
    scoring_config: Dict[str, float] = Field(..., description="Raw weights dictionary from priority_scorer.py")
    weights: Dict[str, float] = Field(..., description="Normalized weight per scoring category (0.0 to 1.0)")
    percentages: Dict[str, int] = Field(..., description="Integer percentage weight per scoring category (0 to 100)")
    total_weight: float = Field(..., description="Sum of category weights")

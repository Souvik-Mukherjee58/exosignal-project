"""Conversion of catalog rows to API responses, and the NaN-safe helpers it needs."""

from typing import Any, Mapping, Optional

import pandas as pd
from fastapi import HTTPException

from app.api.schemas import PlanetDetailResponse, PlanetResponse
from app.services.priority_components import parse_components


def _clean_val(val: Any) -> Any:
    """The value, or None when pandas reports it missing (NaN, NaT, None)."""
    if pd.isna(val):
        return None
    return val


def _float_or_none(val: Any) -> Optional[float]:
    """The value as a float, or None when it is missing (None, NaN, pd.NA). 0.0 stays 0.0."""
    if val is None or pd.isna(val):
        return None
    return float(val)


def _int_or_none(val: Any) -> Optional[int]:
    """The value as an int (ranks are stored as doubles so they can be null), or None when it is missing."""
    if val is None or pd.isna(val):
        return None
    return int(val)


def _flag_or_none(val: Any) -> Optional[bool]:
    """The flag, or None when it is missing."""
    if val is None or pd.isna(val):
        return None
    return bool(val)


def rank_for_response(row: Mapping[str, Any], include_observed: bool = False) -> Optional[int]:
    """The rank a recommendation shows: one scale per request (decision D1, option A).

    Observed planets excluded (the default): `unobserved_rank`, the rank among unobserved eligible planets; a row
    without one falls back to `priority_rank`. Observed planets included: `priority_rank`, the rank among all
    eligible planets, for every row, so ranks never repeat (the two scales used to mix: docs/adr/0011).
    """
    if include_observed:
        return _int_or_none(row.get("priority_rank"))
    unobserved = _int_or_none(row.get("unobserved_rank"))
    return unobserved if unobserved is not None else _int_or_none(row.get("priority_rank"))


def _is_ranked(row: Mapping[str, Any]) -> bool:
    """False only for planets the artifact marks as ineligible for transmission spectroscopy."""
    eligible = row.get("eligible_for_transmission")
    return eligible is None or pd.isna(eligible) or bool(eligible)


def _require_ranked(row: Mapping[str, Any], label: str) -> None:
    if not _is_ranked(row):
        reason = _clean_val(row.get("exclusion_reason")) or "ineligible"
        raise HTTPException(
            status_code=422,
            detail=f"{label} is not ranked (not eligible for transmission spectroscopy: {reason})",
        )


def _observed(row: Mapping[str, Any]) -> Optional[bool]:
    """Whether JWST has observed the planet (already_observed_jwst, the canonical name of its duplicate group)."""
    return _flag_or_none(row.get("already_observed_jwst"))


def _row_to_planet_response(row: Mapping[str, Any]) -> PlanetResponse:
    """Convert a catalog row to PlanetResponse with unified One Score, One Rank.

    Each duplicate group of the catalog (app/catalog_schema.py) is read under its canonical name only, and that one
    value fills every response field of the group: the schema check at load guarantees the twins are equal.
    """
    # The model ranks transmission-eligible planets only. The artifact also stores model outputs for ineligible
    # (e.g. non-transiting) planets, up to 99.99; they are meaningless, so they are never served. The heuristic
    # score is a different quantity and is no substitute.
    ranked = _is_ranked(row)
    p_score = _float_or_none(row.get("priority_score")) if ranked else None
    heuristic = _float_or_none(row.get("target_priority_score"))
    p_rank = _int_or_none(row.get("priority_rank"))
    observed = _observed(row)

    return PlanetResponse(
        planet_name=row.get("planet_name", ""),
        priority_score=p_score,
        priority_rank=p_rank,
        heuristic_habitability_score=heuristic,
        target_priority_score=heuristic,
        ml_priority_score=p_score,
        ml_rank=p_rank,
        rank_delta=int(row["rank_delta"]) if pd.notna(row.get("rank_delta")) else None,
        planet_radius=_clean_val(row.get("planet_radius")),
        planet_mass=_clean_val(row.get("planet_mass")),
        orbital_period=_clean_val(row.get("orbital_period")),
        equilibrium_temperature=_clean_val(row.get("equilibrium_temperature")),
        distance=_clean_val(row.get("distance")),
        hz_status=_clean_val(row.get("hz_status")),
        hz_extrapolated=_flag_or_none(row.get("hz_extrapolated")),
        anomaly_score=_clean_val(row.get("anomaly_score")),
        discovery_method=_clean_val(row.get("discovery_method")),
        is_transiting=_clean_val(row.get("is_transiting")),
        eligible_for_transmission=_clean_val(row.get("eligible_for_transmission")),
        exclusion_reason=_clean_val(row.get("exclusion_reason")),
        already_observed_jwst=observed,
        tsm=_clean_val(row.get("tsm")),
        tsm_threshold=_clean_val(row.get("tsm_threshold")),
        kempton_size_class=_clean_val(row.get("kempton_size_class")),
        percentile_rank=_clean_val(row.get("percentile_rank")) if ranked else None,
        percentile_rank_string=_clean_val(row.get("percentile_rank_string")) if ranked else None,
        oof_ml_rank=int(row["oof_ml_rank"]) if pd.notna(row.get("oof_ml_rank")) else None,
        oof_priority_score=_clean_val(row.get("oof_priority_score")),
        unobserved_rank=int(row["unobserved_rank"]) if pd.notna(row.get("unobserved_rank")) else None,
        is_jwst_target=bool(observed),  # never null in the response: a missing flag means not a target
        mass_is_estimated=_mass_is_estimated(row),
        mass_source=_clean_val(row.get("mass_source")),
    )


def _mass_is_estimated(row: Mapping[str, Any]) -> Optional[bool]:
    """True/False only when the artifact records mass provenance; None (unknown) otherwise.

    The catalog schema always has the column; this build leaves it all null (unknown). Inferring "measured" from
    the presence of a mass was wrong: most archive masses for transiting planets are themselves estimates from a
    mass-radius relation. A null arrives as None, NaN or pd.NA depending on the reader; each is None here.
    """
    return _flag_or_none(row.get("mass_is_estimated"))


def _row_to_planet_detail_response(row: pd.Series) -> PlanetDetailResponse:
    """Detail response = the list response (single source of truth) plus detail-only fields."""
    base = _row_to_planet_response(row).model_dump()
    return PlanetDetailResponse(
        **base,
        priority_components=parse_components(row.get("priority_components"), planet=row.get("planet_name")),
        stellar_effective_temperature=_clean_val(row.get("stellar_effective_temperature")),
        stellar_radius=_clean_val(row.get("stellar_radius")),
        stellar_mass=_clean_val(row.get("stellar_mass")),
        stellar_metallicity=_clean_val(row.get("stellar_metallicity")),
        stellar_name=_clean_val(row.get("stellar_name")),
        semi_major_axis=_clean_val(row.get("semi_major_axis")),
        earth_similarity=_clean_val(row.get("earth_similarity")),
        observational_accessibility=_clean_val(row.get("observational_accessibility")),
        data_quality=_clean_val(row.get("data_quality")),
    )

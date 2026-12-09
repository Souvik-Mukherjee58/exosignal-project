"""Planet mass estimate, TSM and ESM (Kempton et al. 2018) and the Kempton size classes (moved from app.ml.ground_truth, unchanged)."""

from typing import Optional, Tuple

import numpy as np
import pandas as pd


def estimate_planet_mass(radius_earth: Optional[float]) -> float:
    """
    Estimate planet mass from radius. KNOWN DEFECT: above 1.23 R_earth this is not the Chen & Kipping (2017)
    relation it was attributed to, and it underestimates giant planets (docs/SCIENTIFIC_LIMITATIONS.md). The formula is
    unchanged until the model is rebuilt.
    Used when empirical RV or TTV mass measurement is missing in astronomical catalogs.

    - Terran regime (< 1.23 R_earth): M = 0.9718 * R^3.58
    - Neptunian regime (1.23 - 14.26 R_earth): M = 2.69 * R^0.93
    """
    if radius_earth is None or pd.isna(radius_earth) or radius_earth <= 0:
        return float(np.nan)
    r = float(radius_earth)
    if r < 1.23:
        return float(0.9718 * (r**3.58))
    return float(2.69 * (r**0.93))


def estimate_planet_mass_vectorized(radius: np.ndarray | pd.Series) -> np.ndarray:
    """Vectorized estimate_planet_mass (same known defect)."""
    r = np.asarray(radius, dtype=float)
    result = np.full(r.shape, np.nan, dtype=float)
    valid = np.isfinite(r) & (r > 0)
    terran = valid & (r < 1.23)
    neptunian = valid & ~terran

    result[terran] = 0.9718 * (r[terran] ** 3.58)
    result[neptunian] = 2.69 * (r[neptunian] ** 0.93)
    return result


def calculate_tsm(
    radius_earth: Optional[float],
    mass_earth: Optional[float],
    teq_k: Optional[float],
    r_star_solar: Optional[float],
    j_mag: Optional[float],
    k_mag: Optional[float] = None,
) -> float:
    """
    Calculate Kempton et al. (2018) Transmission Spectroscopy Metric (TSM).

    Formula:
        TSM = C * (R_p^3 * T_eq) / (M_p * R_*^2) * 10^(-m_J / 5)

    Scale factor C (Table 1 of Kempton et al. 2018):
        - R_p < 1.5 R_earth: C = 0.190
        - 1.5 <= R_p < 2.75 R_earth: C = 1.26
        - 2.75 <= R_p < 4.0 R_earth: C = 1.28
        - R_p >= 4.0 R_earth: C = 1.15 (extrapolated)
    """
    if radius_earth is None or pd.isna(radius_earth) or radius_earth <= 0:
        return float(np.nan)
    if teq_k is None or pd.isna(teq_k) or teq_k <= 0:
        return float(np.nan)
    if r_star_solar is None or pd.isna(r_star_solar) or r_star_solar <= 0:
        return float(np.nan)

    r = float(radius_earth)
    teq = float(teq_k)
    r_star = float(r_star_solar)

    # Fallback for mass if missing
    effective_mass = mass_earth
    if effective_mass is None or pd.isna(effective_mass) or effective_mass <= 0:
        effective_mass = estimate_planet_mass(r)
    if effective_mass is None or pd.isna(effective_mass) or effective_mass <= 0:
        return float(np.nan)

    # Magnitude resolution: J-band preferred, fallback to K-band + 0.8 mag (standard dwarf offset)
    apparent_mag = j_mag
    if apparent_mag is None or pd.isna(apparent_mag):
        if k_mag is not None and pd.notna(k_mag):
            apparent_mag = float(k_mag) + 0.8
        else:
            return float(np.nan)

    # Determine scale factor C
    if r < 1.5:
        c = 0.190
    elif r < 2.75:
        c = 1.26
    elif r < 4.0:
        c = 1.28
    else:
        c = 1.15

    tsm = c * ((r**3) * teq) / (effective_mass * (r_star**2)) * (10.0 ** (-apparent_mag / 5.0))
    return float(tsm) if np.isfinite(tsm) and tsm >= 0 else float(np.nan)


def calculate_tsm_vectorized(
    radius_earth: np.ndarray | pd.Series,
    mass_earth: np.ndarray | pd.Series,
    teq_k: np.ndarray | pd.Series,
    r_star_solar: np.ndarray | pd.Series,
    j_mag: np.ndarray | pd.Series,
    k_mag: Optional[np.ndarray | pd.Series] = None,
) -> np.ndarray:
    """Vectorized calculation of Transmission Spectroscopy Metric (TSM)."""
    r = np.asarray(radius_earth, dtype=float)
    m = np.asarray(mass_earth, dtype=float)
    teq = np.asarray(teq_k, dtype=float)
    r_star = np.asarray(r_star_solar, dtype=float)
    j = np.asarray(j_mag, dtype=float)
    k = np.asarray(k_mag, dtype=float) if k_mag is not None else np.full_like(r, np.nan)

    est_m = estimate_planet_mass_vectorized(r)
    effective_m = np.where(np.isfinite(m) & (m > 0), m, est_m)

    apparent_mag = np.where(np.isfinite(j), j, np.where(np.isfinite(k), k + 0.8, np.nan))

    c = np.select([r < 1.5, r < 2.75, r < 4.0], [0.190, 1.26, 1.28], default=1.15)

    valid = (
        np.isfinite(r)
        & (r > 0)
        & np.isfinite(teq)
        & (teq > 0)
        & np.isfinite(r_star)
        & (r_star > 0)
        & np.isfinite(effective_m)
        & (effective_m > 0)
        & np.isfinite(apparent_mag)
    )

    result = np.full_like(r, np.nan, dtype=float)
    with np.errstate(all="ignore"):
        tsm = (
            c[valid]
            * ((r[valid] ** 3) * teq[valid])
            / (effective_m[valid] * (r_star[valid] ** 2))
            * (10.0 ** (-apparent_mag[valid] / 5.0))
        )
        finite_mask = np.isfinite(tsm) & (tsm >= 0)
        valid_indices = np.where(valid)[0]
        result[valid_indices[finite_mask]] = tsm[finite_mask]

    return result


def calculate_esm(
    radius_earth: Optional[float],
    teq_k: Optional[float],
    t_star_k: Optional[float],
    r_star_solar: Optional[float],
    k_mag: Optional[float],
) -> float:
    """
    Calculate Kempton et al. (2018) Emission Spectroscopy Metric (ESM).

    Formula:
        ESM = 4.29e6 * (B_7.5(T_day) / B_7.5(T_*)) * (R_p / R_*)^2 * 10^(-m_K / 5)
    where T_day = 1.10 * T_eq, and B_7.5(T) is approximated via Planck's law at lambda = 7.5 um.
    """
    if radius_earth is None or pd.isna(radius_earth) or radius_earth <= 0:
        return float(np.nan)
    if teq_k is None or pd.isna(teq_k) or teq_k <= 0:
        return float(np.nan)
    if t_star_k is None or pd.isna(t_star_k) or t_star_k <= 0:
        return float(np.nan)
    if r_star_solar is None or pd.isna(r_star_solar) or r_star_solar <= 0:
        return float(np.nan)
    if k_mag is None or pd.isna(k_mag):
        return float(np.nan)

    r = float(radius_earth)
    teq = float(teq_k)
    t_star = float(t_star_k)
    r_star = float(r_star_solar)
    km = float(k_mag)

    t_day = 1.10 * teq

    # Planck blackbody function B(lambda, T) at lambda = 7.5 microns (1920 K / T)
    hc_lambda_k = 1920.0
    exp_day = min(500.0, hc_lambda_k / max(1.0, t_day))
    exp_star = min(500.0, hc_lambda_k / max(1.0, t_star))

    try:
        flux_day = 1.0 / (np.exp(exp_day) - 1.0)
        flux_star = 1.0 / (np.exp(exp_star) - 1.0)
    except OverflowError:
        return float(np.nan)

    if flux_star <= 0 or flux_day <= 0:
        return float(np.nan)

    # Earth radius to Solar radius ratio: ~0.009168
    rp_rs_ratio = (r * 0.009168) / r_star

    esm = 4.29e6 * (flux_day / flux_star) * (rp_rs_ratio**2) * (10.0 ** (-km / 5.0))
    return float(esm) if np.isfinite(esm) and esm >= 0 else float(np.nan)


def calculate_esm_vectorized(
    radius_earth: np.ndarray | pd.Series,
    teq_k: np.ndarray | pd.Series,
    t_star_k: np.ndarray | pd.Series,
    r_star_solar: np.ndarray | pd.Series,
    k_mag: np.ndarray | pd.Series,
) -> np.ndarray:
    """Vectorized calculation of Emission Spectroscopy Metric (ESM)."""
    r = np.asarray(radius_earth, dtype=float)
    teq = np.asarray(teq_k, dtype=float)
    t_star = np.asarray(t_star_k, dtype=float)
    r_star = np.asarray(r_star_solar, dtype=float)
    k = np.asarray(k_mag, dtype=float)

    valid = (
        np.isfinite(r)
        & (r > 0)
        & np.isfinite(teq)
        & (teq > 0)
        & np.isfinite(t_star)
        & (t_star > 0)
        & np.isfinite(r_star)
        & (r_star > 0)
        & np.isfinite(k)
    )

    result = np.full_like(r, np.nan, dtype=float)
    t_day = 1.10 * teq
    hc_lambda = 1920.0

    with np.errstate(all="ignore"):
        exp_day = np.clip(hc_lambda / np.maximum(1.0, t_day), None, 500.0)
        exp_star = np.clip(hc_lambda / np.maximum(1.0, t_star), None, 500.0)
        flux_day = 1.0 / (np.exp(exp_day) - 1.0)
        flux_star = 1.0 / (np.exp(exp_star) - 1.0)
        flux_ok = (flux_star > 0) & (flux_day > 0) & valid

        rp_rs_ratio = (r * 0.009168) / r_star
        esm = 4.29e6 * (flux_day / flux_star) * (rp_rs_ratio**2) * (10.0 ** (-k / 5.0))
        finite_esm = np.isfinite(esm) & (esm >= 0) & flux_ok
        result[finite_esm] = esm[finite_esm]

    return result


def get_kempton_size_class_and_threshold(radius_earth: Optional[float]) -> Tuple[str, float]:
    """
    Categorize exoplanet into Kempton et al. (2018) Table 1 size regime and recommended TSM threshold:
    - Terrestrial: Rp < 1.5 R_earth (TSM threshold = 10.0)
    - Small Sub-Neptune: 1.5 <= Rp < 2.75 R_earth (TSM threshold = 90.0)
    - Large Sub-Neptune: 2.75 <= Rp < 4.0 R_earth (TSM threshold = 96.0)
    - Sub-Jovian / Gas Giant: Rp >= 4.0 R_earth (TSM threshold = 84.0)
    """
    if radius_earth is None or pd.isna(radius_earth) or radius_earth <= 0:
        return "Unknown", 10.0
    r = float(radius_earth)
    if r < 1.5:
        return "Terrestrial", 10.0
    elif r < 2.75:
        return "Small Sub-Neptune", 90.0
    elif r < 4.0:
        return "Large Sub-Neptune", 96.0
    else:
        return "Sub-Jovian / Gas Giant", 84.0


def get_kempton_size_class_and_threshold_vectorized(
    radius_earth: np.ndarray | pd.Series,
) -> Tuple[np.ndarray, np.ndarray]:
    """Vectorized Kempton et al. (2018) size regime categorization and threshold assignment."""
    r = np.asarray(radius_earth, dtype=float)
    valid = np.isfinite(r) & (r > 0)

    conds = [
        valid & (r < 1.5),
        valid & (r < 2.75),
        valid & (r < 4.0),
        valid & (r >= 4.0),
    ]
    classes = ["Terrestrial", "Small Sub-Neptune", "Large Sub-Neptune", "Sub-Jovian / Gas Giant"]
    thresholds = [10.0, 90.0, 96.0, 84.0]

    size_classes = np.select(conds, classes, default="Unknown")
    tsm_thresholds = np.select(conds, thresholds, default=10.0)
    return size_classes, tsm_thresholds

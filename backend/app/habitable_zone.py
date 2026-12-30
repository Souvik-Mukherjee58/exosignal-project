"""Habitable-zone edges and status names: the one source of the polynomial, its coefficients and its valid range.

Kopparapu et al. (2014), ApJ 787, L29, read as arXiv 1404.5292v2: Table 1 (PDF page 12), the rows for 1 Earth mass.
S_eff = S_eff_sun + a*T + b*T^2 + c*T^3 + d*T^4, with T = Teff - 5780 K (equation 4), and an edge at
d = sqrt(L / S_eff) AU, L in solar luminosities (equation 5). The 1-Earth-mass rows are used for every planet; the paper
moves the runaway-greenhouse edge for 0.1 and 5 Earth masses. Why, and what that means: docs/design/hz-kopparapu-2014.md.

FeatureEngineering.add_habitable_zone (which builds the catalog) and the dashboard's Goldilocks calculator both use this
module; tests check that the edges computed here equal the catalog's stored ones for every planet.
"""

from typing import Dict, Tuple

import numpy as np

# [S_eff_sun, a, b, c, d] for each edge, innermost first. Checked against the paper: tests/test_hz_values_recorded.py.
COEFFICIENTS: Dict[str, tuple] = {
    "recent_venus": (1.776, 2.136e-4, 2.533e-8, -1.332e-11, -3.097e-15),
    "runaway_greenhouse": (1.107, 1.332e-4, 1.58e-8, -8.308e-12, -1.931e-15),
    "maximum_greenhouse": (0.356, 6.171e-5, 1.698e-9, -3.198e-12, -5.575e-16),
    "early_mars": (0.32, 5.547e-5, 1.526e-9, -2.874e-12, -5.011e-16),
}

# Stellar temperatures (K, both ends included) the fit was made for: the same paper, abstract and section 3.1 (PDF page 9).
TEFF_RANGE_K: Tuple[float, float] = (2600.0, 7200.0)

INSIDE = "Inside HZ"
NEAR = "Near HZ"
OUTSIDE = "Outside HZ"
OUTSIDE_MODEL_RANGE = "Outside model range"  # the star's temperature is known and outside TEFF_RANGE_K
INSUFFICIENT_DATA = "Insufficient data"  # the temperature, the luminosity or the orbit is unknown
HZ_STATUSES: Tuple[str, ...] = (INSIDE, NEAR, OUTSIDE, OUTSIDE_MODEL_RANGE, INSUFFICIENT_DATA)
# The model gives no position for these two: scores treat them alike, as a missing value.
UNCLASSIFIED: Tuple[str, ...] = (OUTSIDE_MODEL_RANGE, INSUFFICIENT_DATA)


def in_model_range(teff: np.ndarray) -> np.ndarray:
    """Whether the fit covers each stellar temperature (K); False where it is unknown."""
    teff = np.asarray(teff, dtype=float)
    return (teff >= TEFF_RANGE_K[0]) & (teff <= TEFF_RANGE_K[1])


def effective_fluxes(teff: np.ndarray) -> Dict[str, np.ndarray]:
    """S_eff of each edge for stellar temperatures `teff` (K); the caller checks the valid range."""
    t_star = np.asarray(teff, dtype=float) - 5780.0
    return {
        edge: s + a * t_star + b * t_star**2 + c * t_star**3 + d * t_star**4
        for edge, (s, a, b, c, d) in COEFFICIENTS.items()
    }


def edges_au(teff: float, luminosity: float) -> Dict[str, float]:
    """The four edges in AU for one star, or {} when the temperature or luminosity is outside the fit."""
    if not (np.isfinite(luminosity) and luminosity > 0 and in_model_range(np.array([teff]))[0]):
        return {}
    fluxes = effective_fluxes(np.array([teff]))
    if any(float(f[0]) <= 0 for f in fluxes.values()):
        return {}
    return {edge: float(np.sqrt(luminosity / f[0])) for edge, f in fluxes.items()}

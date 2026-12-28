"""Habitable-zone edges of Kopparapu et al. (2013, 2014): the one source of the polynomial and its coefficients.

S_eff = S_eff_sun + a*T + b*T^2 + c*T^3 + d*T^4, with T = Teff - 5780 K, and an edge at d = sqrt(L / S_eff) AU,
L in solar luminosities. FeatureEngineering.add_habitable_zone (which builds the catalog) and the dashboard's Goldilocks
calculator both use this module; tests check that the edges computed here equal the catalog's stored hz_inner_edge and
hz_outer_edge for every planet, and that no value changed when the two copies became one.
"""

from typing import Dict

import numpy as np

# [S_eff_sun, a, b, c, d] for each edge, innermost first.
COEFFICIENTS: Dict[str, tuple] = {
    "recent_venus": (1.776, 2.136e-4, 2.533e-8, -1.332e-11, -3.097e-15),
    "runaway_greenhouse": (1.0385, 1.2456e-4, 1.4612e-8, -7.6345e-12, -1.7511e-15),
    "maximum_greenhouse": (0.3507, 5.9578e-5, 1.6707e-9, -3.0058e-12, -5.5064e-16),
    "early_mars": (0.3207, 5.4471e-5, 1.5275e-9, -2.7109e-12, -4.9364e-16),
}

# The polynomial fit holds over this stellar temperature range only.
TEFF_MIN = 1500.0
TEFF_MAX = 15000.0


def effective_fluxes(teff: np.ndarray) -> Dict[str, np.ndarray]:
    """S_eff of each edge for stellar temperatures `teff` (K); the caller checks the valid range."""
    t_star = np.asarray(teff, dtype=float) - 5780.0
    return {
        edge: s + a * t_star + b * t_star**2 + c * t_star**3 + d * t_star**4
        for edge, (s, a, b, c, d) in COEFFICIENTS.items()
    }


def edges_au(teff: float, luminosity: float) -> Dict[str, float]:
    """The four edges in AU for one star, or {} when the temperature or luminosity is outside the fit."""
    if not (np.isfinite(teff) and np.isfinite(luminosity) and luminosity > 0 and TEFF_MIN <= teff <= TEFF_MAX):
        return {}
    fluxes = effective_fluxes(np.array([teff]))
    if any(float(f[0]) <= 0 for f in fluxes.values()):
        return {}
    return {edge: float(np.sqrt(luminosity / f[0])) for edge, f in fluxes.items()}

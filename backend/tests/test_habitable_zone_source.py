"""The habitable-zone polynomial has one source (app/habitable_zone.py), and the catalog builder uses it unchanged.

EXPECTED is a second, independent copy of the values, written out as expressions below. Until 2026-12-30 it held the
values from before the move to one source (commit eb722c6); it now holds those of Kopparapu et al. (2014), Table 1, 1 Earth
mass (docs/design/hz-kopparapu-2014.md).
"""

import inspect
from typing import Dict

import numpy as np
import pandas as pd
import pytest

from app import habitable_zone
from app.services import feature_engineering
from app.services.feature_engineering import FeatureEngineering
from app.services.query_engine import CatalogQueryEngine

EXPECTED = {
    "recent_venus": (1.776, 2.136e-4, 2.533e-8, -1.332e-11, -3.097e-15),
    "runaway_greenhouse": (1.107, 1.332e-4, 1.58e-8, -8.308e-12, -1.931e-15),
    "maximum_greenhouse": (0.356, 6.171e-5, 1.698e-9, -3.198e-12, -5.575e-16),
    "early_mars": (0.32, 5.547e-5, 1.526e-9, -2.874e-12, -5.011e-16),
}


def expected_fluxes(teff: np.ndarray) -> Dict[str, np.ndarray]:
    """The four polynomials written out, signs and order of operations included."""
    t = teff - 5780.0
    return {
        "recent_venus": 1.776 + 2.136e-4 * t + 2.533e-8 * (t**2) - 1.332e-11 * (t**3) - 3.097e-15 * (t**4),
        "runaway_greenhouse": 1.107 + 1.332e-4 * t + 1.58e-8 * (t**2) - 8.308e-12 * (t**3) - 1.931e-15 * (t**4),
        "maximum_greenhouse": 0.356 + 6.171e-5 * t + 1.698e-9 * (t**2) - 3.198e-12 * (t**3) - 5.575e-16 * (t**4),
        "early_mars": 0.32 + 5.547e-5 * t + 1.526e-9 * (t**2) - 2.874e-12 * (t**3) - 5.011e-16 * (t**4),
    }


def catalog_stars() -> np.ndarray:
    """The catalog's stars inside the fitted range that have an edge: real inputs; the stored edges are not used."""
    rows = CatalogQueryEngine.get_instance().get_cursor()
    rows.execute(
        "SELECT stellar_effective_temperature, stellar_luminosity, semi_major_axis, hz_inner_edge, hz_outer_edge "
        "FROM planets WHERE hz_inner_edge IS NOT NULL AND stellar_effective_temperature BETWEEN 2600 AND 7200"
    )
    return np.array(rows.fetchall(), dtype=float)


def test_every_coefficient_is_the_expected_one() -> None:
    assert habitable_zone.COEFFICIENTS == EXPECTED
    assert habitable_zone.TEFF_RANGE_K == (2600.0, 7200.0)


def test_the_fluxes_are_bit_for_bit_those_of_the_expressions() -> None:
    teff = np.concatenate([np.linspace(2600.0, 7200.0, 100_001), catalog_stars()[:, 0]])
    new = habitable_zone.effective_fluxes(teff)
    for edge, expected in expected_fluxes(teff).items():
        assert new[edge].tobytes() == expected.tobytes(), edge


def test_the_catalog_columns_are_bit_for_bit_those_of_the_expressions() -> None:
    stars = catalog_stars()
    teff, lum, sma = stars[:, 0], stars[:, 1], stars[:, 2]
    frame = pd.DataFrame(
        {"stellar_effective_temperature": teff, "stellar_luminosity": lum, "semi_major_axis": sma},
    )
    out = FeatureEngineering().add_habitable_zone(frame)
    expected = expected_fluxes(teff)
    assert len(frame) > 1000
    assert out["hz_inner_edge"].to_numpy().tobytes() == np.sqrt(lum / expected["runaway_greenhouse"]).tobytes()
    assert out["hz_outer_edge"].to_numpy().tobytes() == np.sqrt(lum / expected["maximum_greenhouse"]).tobytes()


@pytest.mark.parametrize("edge", sorted(EXPECTED))
def test_the_catalog_builder_has_no_copy_of_the_coefficients(edge: str) -> None:
    source = inspect.getsource(feature_engineering)
    copies = [value for value in EXPECTED[edge] if repr(abs(value)) in source]
    assert copies == []


def test_the_builder_uses_the_shared_polynomial(monkeypatch: pytest.MonkeyPatch) -> None:
    frame = pd.DataFrame(
        {"stellar_effective_temperature": [5780.0], "stellar_luminosity": [1.0], "semi_major_axis": [1.0]}
    )
    changed = {**habitable_zone.COEFFICIENTS, "runaway_greenhouse": (4.0, 0.0, 0.0, 0.0, 0.0)}
    monkeypatch.setattr(habitable_zone, "COEFFICIENTS", changed)
    assert FeatureEngineering().add_habitable_zone(frame)["hz_inner_edge"].tolist() == [0.5]

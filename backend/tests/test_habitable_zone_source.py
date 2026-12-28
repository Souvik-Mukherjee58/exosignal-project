"""The habitable-zone polynomial has one source (app/habitable_zone.py), and moving it changed no value.

The numbers below are copied from FeatureEngineering.add_habitable_zone as it was before the move (commit eb722c6).
They record what the code used; they are not a claim about the published table.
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

BEFORE = {
    "recent_venus": (1.776, 2.136e-4, 2.533e-8, -1.332e-11, -3.097e-15),
    "runaway_greenhouse": (1.0385, 1.2456e-4, 1.4612e-8, -7.6345e-12, -1.7511e-15),
    "maximum_greenhouse": (0.3507, 5.9578e-5, 1.6707e-9, -3.0058e-12, -5.5064e-16),
    "early_mars": (0.3207, 5.4471e-5, 1.5275e-9, -2.7109e-12, -4.9364e-16),
}


def fluxes_before(teff: np.ndarray) -> Dict[str, np.ndarray]:
    """The four expressions as add_habitable_zone wrote them, signs and order of operations included."""
    t = teff - 5780.0
    return {
        "recent_venus": 1.776 + 2.136e-4 * t + 2.533e-8 * (t**2) - 1.332e-11 * (t**3) - 3.097e-15 * (t**4),
        "runaway_greenhouse": 1.0385 + 1.2456e-4 * t + 1.4612e-8 * (t**2) - 7.6345e-12 * (t**3) - 1.7511e-15 * (t**4),
        "maximum_greenhouse": 0.3507 + 5.9578e-5 * t + 1.6707e-9 * (t**2) - 3.0058e-12 * (t**3) - 5.5064e-16 * (t**4),
        "early_mars": 0.3207 + 5.4471e-5 * t + 1.5275e-9 * (t**2) - 2.7109e-12 * (t**3) - 4.9364e-16 * (t**4),
    }


def catalog_stars() -> np.ndarray:
    rows = CatalogQueryEngine.get_instance().get_cursor()
    rows.execute(
        "SELECT stellar_effective_temperature, stellar_luminosity, semi_major_axis, hz_inner_edge, hz_outer_edge "
        "FROM planets WHERE hz_inner_edge IS NOT NULL"
    )
    return np.array(rows.fetchall(), dtype=float)


def test_every_coefficient_is_the_one_used_before() -> None:
    assert habitable_zone.COEFFICIENTS == BEFORE
    assert (habitable_zone.TEFF_MIN, habitable_zone.TEFF_MAX) == (1500.0, 15000.0)


def test_the_fluxes_are_bit_for_bit_those_of_the_previous_expressions() -> None:
    teff = np.concatenate([np.linspace(1500.0, 15000.0, 100_001), catalog_stars()[:, 0]])
    new = habitable_zone.effective_fluxes(teff)
    for edge, old in fluxes_before(teff).items():
        assert new[edge].tobytes() == old.tobytes(), edge


def test_the_catalog_columns_are_bit_for_bit_those_of_the_previous_expressions() -> None:
    stars = catalog_stars()
    teff, lum, sma = stars[:, 0], stars[:, 1], stars[:, 2]
    frame = pd.DataFrame(
        {"stellar_effective_temperature": teff, "stellar_luminosity": lum, "semi_major_axis": sma},
    )
    out = FeatureEngineering().add_habitable_zone(frame)
    old = fluxes_before(teff)
    assert len(frame) > 1000
    assert out["hz_inner_edge"].to_numpy().tobytes() == np.sqrt(lum / old["runaway_greenhouse"]).tobytes()
    assert out["hz_outer_edge"].to_numpy().tobytes() == np.sqrt(lum / old["maximum_greenhouse"]).tobytes()


@pytest.mark.parametrize("edge", sorted(BEFORE))
def test_the_catalog_builder_has_no_copy_of_the_coefficients(edge: str) -> None:
    source = inspect.getsource(feature_engineering)
    copies = [value for value in BEFORE[edge] if repr(abs(value)) in source]
    assert copies == []


def test_the_builder_uses_the_shared_polynomial(monkeypatch: pytest.MonkeyPatch) -> None:
    frame = pd.DataFrame(
        {"stellar_effective_temperature": [5780.0], "stellar_luminosity": [1.0], "semi_major_axis": [1.0]}
    )
    changed = {**habitable_zone.COEFFICIENTS, "runaway_greenhouse": (4.0, 0.0, 0.0, 0.0, 0.0)}
    monkeypatch.setattr(habitable_zone, "COEFFICIENTS", changed)
    assert FeatureEngineering().add_habitable_zone(frame)["hz_inner_edge"].tolist() == [0.5]

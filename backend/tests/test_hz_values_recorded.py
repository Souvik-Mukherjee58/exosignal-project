"""DOCUMENTATION ONLY: records the habitable-zone values the app uses today, so that a change to them is deliberate.

This test does not say the values are right. They are under review: docs/design/hz-coefficients-review.md. If it fails, a
value changed: that needs the owner's decision, a rebuilt catalog and an updated review document.
"""

import pytest

from app import habitable_zone

RECORDED = {
    "recent_venus": (1.776, 2.136e-4, 2.533e-8, -1.332e-11, -3.097e-15),
    "runaway_greenhouse": (1.0385, 1.2456e-4, 1.4612e-8, -7.6345e-12, -1.7511e-15),
    "maximum_greenhouse": (0.3507, 5.9578e-5, 1.6707e-9, -3.0058e-12, -5.5064e-16),
    "early_mars": (0.3207, 5.4471e-5, 1.5275e-9, -2.7109e-12, -4.9364e-16),
}


@pytest.mark.documentation_only
def test_the_recorded_values_and_their_source_comment() -> None:
    # Found by its keys, not its name: another branch renames the constant.
    used = [v for v in vars(habitable_zone).values() if isinstance(v, dict) and set(v) == set(RECORDED)]
    assert used == [RECORDED]
    assert (habitable_zone.TEFF_MIN, habitable_zone.TEFF_MAX) == (1500.0, 15000.0)
    assert "Kopparapu et al. (2013" in str(habitable_zone.__doc__)

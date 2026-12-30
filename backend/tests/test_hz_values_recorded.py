"""The habitable-zone values are those of the paper, digit by digit.

Source: Kopparapu et al. (2014), ApJ 787, L29, read as arXiv 1404.5292v2: Table 1 (PDF page 12), the rows for 1 Earth
mass; the temperature range is on PDF pages 1 and 9. If this test fails, a value changed: that needs the owner's decision,
a rebuilt catalog and model, and an updated docs/design/hz-kopparapu-2014.md.
"""

from decimal import Decimal
from math import sqrt

import pytest

from app import habitable_zone

# As printed: S_eff,sun, then a, b, c, d as mantissa and power of ten.
PAPER = {
    "recent_venus": ("1.776", "2.136e-4", "2.533e-8", "-1.332e-11", "-3.097e-15"),
    "runaway_greenhouse": ("1.107", "1.332e-4", "1.58e-8", "-8.308e-12", "-1.931e-15"),
    "maximum_greenhouse": ("0.356", "6.171e-5", "1.698e-9", "-3.198e-12", "-5.575e-16"),
    "early_mars": ("0.32", "5.547e-5", "1.526e-9", "-2.874e-12", "-5.011e-16"),
}
NAMES = ("S_eff_sun", "a", "b", "c", "d")


def test_the_table_has_the_four_edges_and_nothing_else() -> None:
    assert list(habitable_zone.COEFFICIENTS) == list(PAPER)
    assert all(len(row) == 5 for row in habitable_zone.COEFFICIENTS.values())


@pytest.mark.parametrize("edge", PAPER)
@pytest.mark.parametrize("index", range(5), ids=NAMES)
def test_every_coefficient_equals_the_paper(edge: str, index: int) -> None:
    assert Decimal(repr(habitable_zone.COEFFICIENTS[edge][index])) == Decimal(PAPER[edge][index])


def test_the_range_and_the_citation() -> None:
    assert habitable_zone.TEFF_RANGE_K == (2600.0, 7200.0)
    citation = str(habitable_zone.__doc__)
    assert "Kopparapu et al. (2014), ApJ 787, L29" in citation and "1404.5292v2" in citation and "Table 1" in citation


def test_the_suns_edges_follow_from_the_constants() -> None:
    """At 5780 K the polynomial is its constant, so an edge is 1 / sqrt(S_eff_sun) AU."""
    sun = habitable_zone.edges_au(5780.0, 1.0)
    assert sun == pytest.approx({edge: 1 / sqrt(float(row[0])) for edge, row in PAPER.items()}, rel=1e-12)
    assert {edge: round(au, 4) for edge, au in sun.items()} == {
        "recent_venus": 0.7504,
        "runaway_greenhouse": 0.9504,
        "maximum_greenhouse": 1.6760,
        "early_mars": 1.7678,
    }

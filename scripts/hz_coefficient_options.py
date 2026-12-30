"""What each choice of habitable-zone coefficients and temperature range would change in the served catalog.

    cd backend && python ../scripts/hz_coefficient_options.py

Evidence for docs/design/hz-coefficients-review.md, which led to docs/design/hz-kopparapu-2014.md. Offline; writes nothing
and changes nothing in the app. The formula is repeated here on purpose, so that other coefficients can be tried without
touching the app's; the first check is that with the values catalog v1_2026-10-29 was built with (BEFORE) it gives the
stored hz_status of every planet. It knows no "Outside model range": such planets count as "Insufficient data" here.
"""

from collections import Counter
from pathlib import Path
from typing import Dict, Tuple

import numpy as np
import pandas as pd

BACKEND = Path(__file__).resolve().parents[1] / "backend"

EDGES = ("recent_venus", "runaway_greenhouse", "maximum_greenhouse", "early_mars")
Table = Dict[str, Tuple[float, ...]]

# The app's values until 2026-12-30, with which catalog v1_2026-10-29 was built, and their temperature range.
CATALOG = "v1_2026-10-29"
BEFORE: Table = {
    "recent_venus": (1.776, 2.136e-4, 2.533e-8, -1.332e-11, -3.097e-15),
    "runaway_greenhouse": (1.0385, 1.2456e-4, 1.4612e-8, -7.6345e-12, -1.7511e-15),
    "maximum_greenhouse": (0.3507, 5.9578e-5, 1.6707e-9, -3.0058e-12, -5.5064e-16),
    "early_mars": (0.3207, 5.4471e-5, 1.5275e-9, -2.7109e-12, -4.9364e-16),
}
BEFORE_RANGE = (1500.0, 15000.0)
# Kopparapu et al. 2013, Table 3: arXiv 1301.6674v1 (page 26) and v2 (page 27), which are the same.
ARXIV_2013: Table = {
    "recent_venus": (1.7753, 1.4316e-4, 2.9875e-9, -7.5702e-12, -1.1635e-15),
    "runaway_greenhouse": (1.0512, 1.3242e-4, 1.5418e-8, -7.9895e-12, -1.8328e-15),
    "maximum_greenhouse": (0.3438, 5.8942e-5, 1.6558e-9, -3.0045e-12, -5.2983e-16),
    "early_mars": (0.3179, 5.4513e-5, 1.5313e-9, -2.7786e-12, -4.8997e-16),
}
# Kopparapu et al. 2014, Table 1 for 1 Earth mass: arXiv 1404.5292v2 (page 12).
ARXIV_2014: Table = {
    "recent_venus": (1.776, 2.136e-4, 2.533e-8, -1.332e-11, -3.097e-15),
    "runaway_greenhouse": (1.107, 1.332e-4, 1.58e-8, -8.308e-12, -1.931e-15),
    "maximum_greenhouse": (0.356, 6.171e-5, 1.698e-9, -3.198e-12, -5.575e-16),
    "early_mars": (0.32, 5.547e-5, 1.526e-9, -2.874e-12, -5.011e-16),
}


def status(df: pd.DataFrame, table: Table, low: float, high: float) -> np.ndarray:
    """FeatureEngineering.add_habitable_zone's classification with other coefficients and another range."""
    teff, lum, sma = (
        df[c].to_numpy(dtype=float) for c in ("stellar_effective_temperature", "stellar_luminosity", "semi_major_axis")
    )
    with np.errstate(all="ignore"):
        valid = np.isfinite(lum) & (lum > 0) & np.isfinite(teff) & (teff >= low) & (teff <= high)
        valid &= np.isfinite(sma) & (sma > 0)
        t = np.where(valid, teff - 5780.0, 0.0)
        flux = [s + a * t + b * t**2 + c * t**3 + d * t**4 for s, a, b, c, d in (table[e] for e in EDGES)]
        ok = valid & np.logical_and.reduce([f > 0 for f in flux])
        venus, runaway, maximum, mars = (np.sqrt(lum / f) for f in flux)
        inside = ok & (sma >= runaway) & (sma <= maximum)
        near = ok & ~inside & (sma >= venus) & (sma <= mars)
    return np.select([inside, near, ok], ["Inside HZ", "Near HZ", "Outside HZ"], default="Insufficient data")


def main() -> None:
    df = pd.read_parquet(BACKEND / "artifacts" / CATALOG / "planets.parquet")
    app, wide = BEFORE, BEFORE_RANGE
    now = status(df, app, *wide)
    differing = int((now != df["hz_status"].to_numpy()).sum())
    if differing:
        raise SystemExit(f"this script does not reproduce the stored hz_status: {differing} planets differ")
    print(f"catalog {CATALOG}: {len(df)} planets; stored hz_status reproduced for all of them\n")

    teff = df["stellar_effective_temperature"]
    print(
        f"planets with a status today whose star is outside 2600-7200 K: "
        f"{int(((now != 'Insufficient data') & ~teff.between(2600, 7200)).sum())}"
    )
    print(f"rows of the old values equal to arXiv 2013 Table 3: {[e for e in EDGES if app[e] == ARXIV_2013[e]]}")
    print(f"rows of the old values equal to arXiv 2014 Table 1: {[e for e in EDGES if app[e] == ARXIV_2014[e]]}\n")

    fit = (2600.0, 7200.0)
    options = {
        "as it is": (app, wide),
        "range 2600-7200 K only": (app, fit),
        "runaway row from arXiv 2013 only": ({**app, "runaway_greenhouse": ARXIV_2013["runaway_greenhouse"]}, wide),
        "all rows from arXiv 2013": (ARXIV_2013, wide),
        "all rows from arXiv 2013, range 2600-7200 K": (ARXIV_2013, fit),
        "all rows from arXiv 2014": (ARXIV_2014, wide),
        "all rows from arXiv 2014, range 2600-7200 K": (ARXIV_2014, fit),
    }
    print("| Option | Inside HZ | Near HZ | Outside HZ | Insufficient data | Planets that change |")
    print("| --- | --- | --- | --- | --- | --- |")
    moves = {}
    for name, (table, limits) in options.items():
        new = status(df, table, *limits)
        count = Counter(new)
        cells = [count[s] for s in ("Inside HZ", "Near HZ", "Outside HZ", "Insufficient data")]
        print(f"| {name} | {' | '.join(map(str, cells))} | {int((new != now).sum())} |")
        moves[name] = Counter((a, b) for a, b in zip(now, new) if a != b)
    print("\nchanges:")
    for name, counted in moves.items():
        for (a, b), n in sorted(counted.items()):
            print(f"- {name}: {a} -> {b}: {n}")

    print("\nedges for the Sun (5780 K, 1 solar luminosity), AU")
    for name, table in (("before", app), ("arXiv 2013", ARXIV_2013), ("arXiv 2014", ARXIV_2014)):
        print(f"- {name}: " + ", ".join(f"{e} {np.sqrt(1 / table[e][0]):.4f}" for e in EDGES))


if __name__ == "__main__":
    main()

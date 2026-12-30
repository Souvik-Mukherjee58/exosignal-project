# Habitable zone: Kopparapu et al. (2014) coefficients and an enforced temperature range

Status: decided by the owner (Souvik), 2026-12-30. Phase 1: code and compare report. **The served artifact is not updated yet.**

## Decision

1. All four edges use Kopparapu et al. (2014), Table 1, the 1-Earth-mass rows.
2. The fit is used only for 2600 K ≤ T_eff ≤ 7200 K, both ends included.
3. A star with a known temperature outside that range gets a new status, `Outside model range`.
   A star without a temperature stays `Insufficient data`.
4. The 1-Earth-mass assumption is documented as a limitation.

## Source

Kopparapu, Ramirez, SchottelKotte, Kasting, Domagal-Goldman and Eymet (2014), ApJ 787, L29; read as arXiv 1404.5292**v2**.

| What                    | Where                                              |
| ----------------------- | -------------------------------------------------- |
| The 20 coefficients     | Table 1, the rows marked 1 Earth mass, PDF page 12 |
| The polynomial          | Equation 4, PDF page 9                             |
| 2600 K ≤ T_eff ≤ 7200 K | PDF page 1 (abstract) and page 9 (section 3.1)     |

The values were read from the PDF by a script and compared as exact decimals with the "arXiv 2014, Table 1" column of
[hz-coefficients-review.md](hz-coefficients-review.md): 20 of 20 are equal (2026-12-30). The published journal version was not read.

## Why

- **One source.** Before, one row came from this table and three rows from a source nobody could identify. Edges from different
  model runs are not consistent with each other: the width of the zone then depends on which rows were mixed.
- **An enforced range.** The polynomial is a fit. Outside its range it still returns a number, but no model run supports it. The code
  accepted 1500-15000 K, so 55 planets had a status that the paper does not support.
- **A separate status.** "Insufficient data" says that a measurement is missing. For these stars nothing is missing; the model does not
  cover them. One word for both would send a reader looking for data that exists.

## How each layer treats `Outside model range`

| Layer                                               | Treatment                                                                                                     |
| --------------------------------------------------- | ------------------------------------------------------------------------------------------------------------- |
| `app/habitable_zone.py`                             | the one place for the coefficients, the range (`TEFF_RANGE_K`) and the status names                           |
| Catalog build                                       | status set from the temperature alone, also when the luminosity or the orbit is unknown                       |
| `hz_inner_edge`, `hz_outer_edge`, `insolation_flux` | empty, as for a star outside the old range                                                                    |
| `hz_data_available`                                 | false: there is no classification to use                                                                      |
| Catalog schema                                      | `hz_status` is a string column; no change                                                                     |
| Ranking feature `hz_proximity_score`                | 0.30, exactly the value of a missing status. No number is extrapolated                                        |
| Target score                                        | 0.30 for the habitable-zone part, exactly as for a missing status                                             |
| API                                                 | returned in `hz_status`, accepted by the `hz_status` filter, counted in `hz_distribution`; `edges_au` is null |
| Frontend                                            | its own badge and explanation, an option in the filter, its own slice in the counts                           |

**0.30 is not a neutral value.** It lies above `Outside HZ` (0.15). A planet that moves from `Outside HZ` to the new status therefore
gains, and one that moves from `Inside HZ` (1.0) loses. This rule already applied to missing data; the report below shows its effect.

**Precedence.** A star outside the range gets the new status even if its luminosity or its planet's orbit is also unknown, because its
temperature alone rules the model out. `hz_coefficient_options.py` counts such planets as "Insufficient data", so the numbers differ by them.

## Limitation: 1 Earth mass

The paper gives the runaway-greenhouse row for 0.1, 1 and 5 Earth masses. The other three rows are the same for all three masses.
We use 1 Earth mass for every planet:

- The inner conservative edge is about 10% (in flux) too far in for 0.1 Earth masses and about 7% too far out for 5 (paper, page 9).
- Most catalog masses are missing or estimated, so choosing a row by mass would add an error of unknown size.
- The paper covers 0.1-5 Earth masses. For a gas giant, "Inside HZ" describes only the orbit.

## Failure modes

| Failure                                           | Effect                                         | Protection                                                                    |
| ------------------------------------------------- | ---------------------------------------------- | ----------------------------------------------------------------------------- |
| The code is deployed with the old artifact        | the API returns new edges with old statuses    | the provenance and edge tests fail until the artifact is rebuilt              |
| A coefficient is mistyped                         | wrong edges for every planet                   | a test holds all 20 values, and the Sun's edges, against the paper            |
| A second range check with other limits is added   | layers disagree                                | one constant; boundary tests at 2599, 2600, 7200 and 7201 K                   |
| A reader takes the new status for "not habitable" | wrong conclusion, for example about TRAPPIST-1 | the explanation next to the badge says that the model does not cover the star |
| A temperature is revised across 2600 K            | the status changes with the next snapshot      | none; TRAPPIST-1 (2566 K) is 34 K below the limit                             |

## What the compare report must show

Status counts, every planet whose status changed, rank correlation and top-k overlap, the largest rank and score moves with their reason,
the evaluation metrics before and after, and every well-known planet that lost its status.

## Compare report

_Added after the scratch rebuild._

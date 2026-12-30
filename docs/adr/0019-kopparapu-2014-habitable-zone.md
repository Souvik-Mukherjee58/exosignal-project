# ADR 0019: Kopparapu 2014 coefficients and an enforced validity range

- **Status**: Proposed; the science was decided by the owner on 2026-12-30 and the rule outside the range revised the same day; accepted when the pull request is merged
- **Date**: 2026-12-30
- **Design and compare report**: [docs/design/hz-kopparapu-2014.md](../design/hz-kopparapu-2014.md)
- **Evidence**: [docs/design/hz-coefficients-review.md](../design/hz-coefficients-review.md)

## Context

The four habitable-zone edges came from more than one source: one row from the 2014 paper and three rows from a source nobody could identify.
The code also used the fit for stars of 1500-15000 K, although it was made for 2600-7200 K.

## Decision

- All four edges use Kopparapu et al. (2014), ApJ 787, L29 (arXiv 1404.5292v2), Table 1, the rows for 1 Earth mass.
- The fit is valid for 2600 K <= T_eff <= 7200 K.
- For a star outside that range the status is computed at its real temperature and at the nearest end of the range. If both agree, that is the
  status. If they differ, the status is `Outside model range`. Either way `hz_extrapolated` is true.
- A missing temperature stays `Insufficient data`, with `hz_extrapolated` false.
- An extrapolated position scores like any other. `Outside model range` scores as a missing value, but never above `Outside HZ`:
  min(0.30, 0.15) = 0.15.
- The served artifact is updated in a separate step that the owner approves. Code and artifact go live together.

## Alternatives rejected

| Alternative                                                                                 | Why not                                                                                                                                |
| ------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------- |
| Keep the values as they are                                                                 | the edges mix sources, and three rows cannot be cited                                                                                  |
| The 2013 values corrected by the erratum                                                    | the erratum could not be read, and the 2014 paper is the later work of the same group                                                  |
| `Outside model range` for every star outside the range (the first version of this decision) | TRAPPIST-1, 34 K below the range, lost its status; and because the status scored above `Outside HZ`, WASP-33 b rose from rank 25 to 13 |
| Clamp the temperature to 2600 or 7200 K                                                     | gives every star an edge, but of another star; the reader cannot see that the number is invented                                       |
| Report such stars as `Insufficient data`                                                    | nothing is missing; the model does not cover them                                                                                      |

## Consequences

- TRAPPIST-1 (2566 K) keeps its statuses, marked as extrapolated.
- **Agreement shows that the status does not depend on the extrapolation, not that it is correct.** Both computations use the same polynomial,
  and no climate model covers these stars.
- In the scratch rebuild 21 planets change status, the top 10 and top 50 keep their planets, and the production model's average precision
  falls from 0.4597 to 0.4437, on unverified labels. The first rule gave 0.4087.
- `Outside model range` is rare: 9 planets, none ranked. The fit gives no zone at all for their stars.
- Until the artifact is updated, the code and the served catalog disagree. Six tests and `reproduce_artifact.py` fail on purpose.
- **1 Earth mass is assumed for every planet.** For 0.1 and 5 Earth masses the paper moves the inner conservative edge by about 10% and 7%
  in flux. For a gas giant, `Inside HZ` describes only the orbit.

## Rollback

Revert the pull request. The served artifact `v1_2026-10-29` was built with the old values and fits the old code.

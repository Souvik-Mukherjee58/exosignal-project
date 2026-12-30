# Habitable zone: Kopparapu et al. (2014) coefficients and an enforced temperature range

Status: decided by the owner (Souvik), 2026-12-30; item 3 revised by the owner on the same day. Phase 1: code and compare report. **The served artifact is not updated yet.**

## Decision

1. All four edges use Kopparapu et al. (2014), Table 1, the 1-Earth-mass rows.
2. The fit is valid for 2600 K ≤ T_eff ≤ 7200 K, both ends included.
3. Outside that range a status is given only if extrapolating does not change it, and it is marked `hz_extrapolated`. If it does change, the
   status is `Outside model range`. A star without a temperature stays `Insufficient data`.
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
- **A visible range.** The polynomial is a fit. Outside its range it still returns a number, but no model run supports it. The code
  accepted 1500-15000 K, so 55 planets had a status that the paper does not support, and nothing said so.
- **A separate status.** "Insufficient data" says that a measurement is missing. For these stars nothing is missing; the model does not
  give a dependable answer. One word for both would send a reader looking for data that exists.

## The rule for stars outside the range (revised)

The first version of this decision gave every star outside 2600-7200 K the status `Outside model range` (the _strict_ rule). The compare
report showed two bad effects, so the owner revised it on the same day, before any artifact was built:

- **TRAPPIST-1 lost its status** although its star, at 2566 K, is only 34 K (1.3%) below the range.
- **Planets rose for no physical reason.** The new status scored 0.30, as missing data does, and `Outside HZ` scores 0.15. WASP-33 b, far
  too close to its star for any habitable zone, went from rank 25 to 13.

**The revised rule.** For a star outside the range the status is computed twice:

1. at the star's real temperature, which extrapolates the fit;
2. at the nearest end of the range, 2600 or 7200 K.

Luminosity and orbit are the same both times.

| Star's temperature | The two results | `hz_status`           | `hz_extrapolated` |
| ------------------ | --------------- | --------------------- | ----------------- |
| 2600-7200 K        | (not needed)    | the position          | false             |
| Outside the range  | the same        | that result           | true              |
| Outside the range  | different       | `Outside model range` | true              |
| Unknown            | (none)          | `Insufficient data`   | false             |

Two cases follow from the rule and are easy to miss:

- **The fit can break down.** Far above the range the polynomial gives a negative flux for some edge, so there is no position at the real
  temperature. That differs from the position at 7200 K, so the status is `Outside model range`.
- **The luminosity or the orbit is unknown.** Neither computation gives a position. They agree on `Insufficient data`, which is also the truth:
  a measurement is missing. `hz_extrapolated` is true, because it says only that the star is outside the range. The interface shows
  the badge "extrapolated" only next to a position.

**What agreement does not show.** It shows that the status does not depend on the extrapolation. It does **not** show that the status is
correct. Both results use the same polynomial, and no climate model was run for such a star. The test also gets weaker with distance from the
range: for a star of 10000 K, 7200 K is a poor stand-in.

## How each layer treats it

| Layer                                               | Treatment                                                                                                                           |
| --------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------- |
| `app/habitable_zone.py`                             | the one place for the coefficients, the range, the status names, the rule (`classify`) and the score of each status                 |
| `hz_inner_edge`, `hz_outer_edge`, `insolation_flux` | empty outside the range, as before the revision: the two computations agree on the status, not on the edges                         |
| `hz_data_available`                                 | true when there is a position, extrapolated or not                                                                                  |
| Catalog schema                                      | new optional column `hz_extrapolated` (bool). Optional, because the served artifact does not have it; it is then null               |
| Ranking feature and target score                    | a position scores the same whether it is extrapolated or not; `Outside model range` scores as below                                 |
| API                                                 | new field `hz_extrapolated` (true, false, or null when the artifact does not record it) wherever `hz_status` is returned per planet |
| Frontend                                            | a badge "extrapolated" with a short explanation next to the status                                                                  |

### Score of `Outside model range`

It is treated like a missing value, **but never better than `Outside HZ`**: its score is `min(missing, Outside HZ)` = min(0.30, 0.15) = 0.15.
The missing value is always the higher one, so the limit applies to every planet with this status. The weight of the zone in the target
score is positive, and the ranking model sees the same number for both statuses. So a planet cannot score higher by having this status
than by having `Outside HZ`. Missing data itself keeps 0.30: that rule is older and not part of this decision.

## Limitation: 1 Earth mass

The paper gives the runaway-greenhouse row for 0.1, 1 and 5 Earth masses. The other three rows are the same for all three masses.
We use 1 Earth mass for every planet:

- The inner conservative edge is about 10% (in flux) too far in for 0.1 Earth masses and about 7% too far out for 5 (paper, page 9).
- Most catalog masses are missing or estimated, so choosing a row by mass would add an error of unknown size.
- The paper covers 0.1-5 Earth masses. For a gas giant, "Inside HZ" describes only the orbit.

## Failure modes

| Failure                                                         | Effect                                                             | Protection                                                         |
| --------------------------------------------------------------- | ------------------------------------------------------------------ | ------------------------------------------------------------------ |
| The code is deployed with the old artifact                      | the API returns new edges with old statuses                        | the provenance and edge tests fail until the artifact is rebuilt   |
| A coefficient is mistyped                                       | wrong edges for every planet                                       | a test holds all 20 values, and the Sun's edges, against the paper |
| A second range check with other limits is added                 | layers disagree                                                    | one constant; boundary tests at 2599, 2600, 7200 and 7201 K        |
| A reader takes an extrapolated status for a modelled one        | too much trust, for example in TRAPPIST-1 e                        | the badge "extrapolated" and its explanation; the flag in the API  |
| The extrapolation is wrong in the same way at both temperatures | a wrong status that looks stable                                   | none: agreement is not evidence of correctness                     |
| A temperature is revised across 2600 K                          | the flag changes; the status only if it depends on the temperature | the rule itself                                                    |

## What the compare report must show

Status counts, every planet whose status changed, rank correlation and top-k overlap, the largest rank and score moves with their reason,
the evaluation metrics before and after, and every well-known planet that lost its status.

## Compare report

Measured on 2026-12-30: AMD Ryzen 7 8840HS, 32 GB RAM, Windows 11, Python 3.11.15. All three versions come from the same raw snapshot:

- **Before:** the served catalog `v1_2026-10-29` (6451 planets, 4643 ranked).
- **Strict:** a scratch rebuild with the first rule, `v2_2026-12-30-hz2014`. Its full report is in this file at commit 247afa3.
- **Revised:** a scratch rebuild with the present rule, `v2_2026-12-30-hz2014-rev1`.

Neither rebuild is registered or in the repository.

### How it was built

`python -m app.pipeline build` **refuses to build**: "Fewer than 15 verified labels exist (found 0)". No label is human-approved. For this
comparison only, the pipeline's steps were run one by one with the 32 unverified labels stored in the served catalog, as
`scripts/reproduce_artifact.py` does. A control run of the old code gave the served catalog again: no rank and no status differs, and
the benchmark tables are identical. All differences below therefore come from this change. All metrics are provisional, like the labels.

### Summary

| Question                                            | Strict      | Revised            |
| --------------------------------------------------- | ----------- | ------------------ |
| Planets whose status changed                        | 91          | **21**             |
| Planets with `Outside model range`                  | 80          | **9**, none ranked |
| Planets that lost `Inside HZ`                       | 7           | **3**              |
| Spearman correlation of `priority_rank` with before | 0.999825    | **0.999945**       |
| Overlap of the top 10, 50 and 100 with before       | 8, 48, 98   | **10, 50, 99**     |
| Average precision of the production model (0.4597)  | 0.4087      | **0.4437**         |
| Its 95% interval (before: 0.360-0.569)              | 0.317-0.512 | 0.343-0.553        |
| Median leave-one-host-out rank (41.5)               | 54.5        | **41.0**           |

### To look at before approving the artifact

1. **The two problems of the strict rule are gone.** TRAPPIST-1 keeps its statuses, now flagged, and e, f and g keep ranks 5, 10 and 14.
   WASP-33 b is at 27 (before 25, strict 13).
2. **Average precision is still 0.016 lower than before.** The coefficients cause this: with the new coefficients and the old range the model
   gives the same 0.4437. The intervals overlap and it stays the best of the nine models.
3. **Three planets lose `Inside HZ`**, all because of the coefficients: TOI-4600 c, HD 114783 b and 47 UMa b, now `Near HZ`. TOI-4600 c has the
   largest move, from rank 2834 to 3409.
4. **LP 890-9 c** goes from rank 34 to 15: the runaway edge moves inwards and its status goes from `Near HZ` to `Inside HZ`.

### Status counts

| Status              | Before | Strict | Revised |
| ------------------- | ------ | ------ | ------- |
| Inside HZ           | 182    | 183    | 187     |
| Near HZ             | 100    | 94     | 95      |
| Outside HZ          | 5343   | 5293   | 5344    |
| Outside model range | 0      | 80     | 9       |
| Insufficient data   | 826    | 801    | 816     |

`hz_extrapolated` is true for the 80 planets of stars outside the range. 56 of them have a position, 9 are `Outside model range` and 15
are `Insufficient data` because the luminosity or the orbit is unknown. For the other 6371 planets the strict and the revised status are equal.

`hz_coefficient_options.py` predicts 183 / 94 / 5293 inside the range, which is the strict result. It does not know the revised rule.

### TRAPPIST-1 and WASP-33 b

| Planet       | Status before | Status strict       | Status revised | hz_extrapolated | Rank before | Rank strict | Rank revised |
| ------------ | ------------- | ------------------- | -------------- | --------------- | ----------- | ----------- | ------------ |
| TRAPPIST-1 b | Outside HZ    | Outside model range | Outside HZ     | true            | 30          | 17          | 31           |
| TRAPPIST-1 c | Outside HZ    | Outside model range | Outside HZ     | true            | 33          | 19          | 32           |
| TRAPPIST-1 d | Near HZ       | Outside model range | Near HZ        | true            | 11          | 20          | 11           |
| TRAPPIST-1 e | Inside HZ     | Outside model range | Inside HZ      | true            | 5           | 37          | 5            |
| TRAPPIST-1 f | Inside HZ     | Outside model range | Inside HZ      | true            | 10          | 77          | 10           |
| TRAPPIST-1 g | Inside HZ     | Outside model range | Inside HZ      | true            | 14          | 152         | 14           |
| TRAPPIST-1 h | Outside HZ    | Outside model range | Outside HZ     | true            | 509         | 295         | 517          |
| WASP-33 b    | Outside HZ    | Outside model range | Outside HZ     | true            | 25          | 13          | 27           |

### Planets that end up `Outside model range`

Nine planets of eight stars: kap And b, DP Leo b, mu2 Sco b, KOI-55 b and c, V0391 Peg b, 2MASS J19383260+4603591 b, NY Vir b and NSVS 14256825 b.
**None has a rank**, because none is eligible for transmission spectroscopy. In all nine cases the fit breaks down at the star's temperature
(11327 K and hotter); no planet has two different positions.

As a missing value they would score 0.30, above `Outside HZ`. The limit therefore applies to **all 9**, and they score 0.15. They were
`Insufficient data` before, so their target scores fall by 2.1.

### Every planet of a star outside the range

"The fit breaks down" means that the polynomial gives a negative flux for at least one edge.

| Planet                        | T_eff, K | At its own T_eff          | At the nearest end | Final status        | Rank before | Rank strict | Rank revised |
| ----------------------------- | -------- | ------------------------- | ------------------ | ------------------- | ----------- | ----------- | ------------ |
| TRAPPIST-1 e                  | 2566     | Inside HZ                 | Inside HZ          | Inside HZ           | 5           | 37          | 5            |
| TRAPPIST-1 f                  | 2566     | Inside HZ                 | Inside HZ          | Inside HZ           | 10          | 77          | 10           |
| TRAPPIST-1 g                  | 2566     | Inside HZ                 | Inside HZ          | Inside HZ           | 14          | 152         | 14           |
| bet Pic c                     | 8039     | Inside HZ                 | Inside HZ          | Inside HZ           | -           | -           | -            |
| TRAPPIST-1 d                  | 2566     | Near HZ                   | Near HZ            | Near HZ             | 11          | 20          | 11           |
| WASP-33 b                     | 7430     | Outside HZ                | Outside HZ         | Outside HZ          | 25          | 13          | 27           |
| TRAPPIST-1 b                  | 2566     | Outside HZ                | Outside HZ         | Outside HZ          | 30          | 17          | 31           |
| TRAPPIST-1 c                  | 2566     | Outside HZ                | Outside HZ         | Outside HZ          | 33          | 19          | 32           |
| WASP-189 b                    | 8000     | Outside HZ                | Outside HZ         | Outside HZ          | 94          | 47          | 93           |
| KELT-20 b                     | 8720     | Outside HZ                | Outside HZ         | Outside HZ          | 96          | 46          | 90           |
| TOI-1518 b                    | 7299     | Outside HZ                | Outside HZ         | Outside HZ          | 188         | 100         | 187          |
| MASCARA-4 b                   | 7800     | Outside HZ                | Outside HZ         | Outside HZ          | 261         | 140         | 258          |
| KELT-17 b                     | 7454     | Outside HZ                | Outside HZ         | Outside HZ          | 283         | 159         | 281          |
| KELT-9 b                      | 9270     | Outside HZ                | Outside HZ         | Outside HZ          | 287         | 153         | 283          |
| TOI-1431 b                    | 7690     | Outside HZ                | Outside HZ         | Outside HZ          | 390         | 252         | 391          |
| WASP-178 b                    | 9360     | Outside HZ                | Outside HZ         | Outside HZ          | 419         | 259         | 405          |
| TRAPPIST-1 h                  | 2566     | Outside HZ                | Outside HZ         | Outside HZ          | 509         | 295         | 517          |
| MASCARA-1 b                   | 7490     | Outside HZ                | Outside HZ         | Outside HZ          | 548         | 359         | 547          |
| HAT-P-70 b                    | 8450     | Outside HZ                | Outside HZ         | Outside HZ          | 675         | 484         | 671          |
| TOI-159 b                     | 7287     | Outside HZ                | Outside HZ         | Outside HZ          | 679         | 489         | 673          |
| KELT-19 A b                   | 7500     | Outside HZ                | Outside HZ         | Outside HZ          | 682         | 499         | 681          |
| NGTS-33 b                     | 7437     | Outside HZ                | Outside HZ         | Outside HZ          | 695         | 495         | 687          |
| KELT-21 b                     | 7598     | Outside HZ                | Outside HZ         | Outside HZ          | 933         | 726         | 933          |
| HAT-P-69 b                    | 7394     | Outside HZ                | Outside HZ         | Outside HZ          | 948         | 740         | 948          |
| KOI-13 b                      | 7650     | Outside HZ                | Outside HZ         | Outside HZ          | 1051        | 828         | 1049         |
| HATS-70 b                     | 7930     | Outside HZ                | Outside HZ         | Outside HZ          | 1608        | 1412        | 1601         |
| TOI-1994 b                    | 7700     | Outside HZ                | Outside HZ         | Outside HZ          | 1697        | 1504        | 1692         |
| TOI-2497 b                    | 7360     | Outside HZ                | Outside HZ         | Outside HZ          | 2026        | 1846        | 2023         |
| TOI-4588 b                    | 7746     | Outside HZ                | Outside HZ         | Outside HZ          | 2797        | 2522        | 2796         |
| HD 56414 b                    | 8500     | Outside HZ                | Outside HZ         | Outside HZ          | 3539        | 3282        | 3534         |
| Kepler-462 b                  | 7500     | Outside HZ                | Outside HZ         | Outside HZ          | 4539        | 4477        | 4534         |
| Kepler-1115 b                 | 8480     | Outside HZ                | Outside HZ         | Outside HZ          | 4579        | 4551        | 4580         |
| Kepler-462 c                  | 7500     | Outside HZ                | Outside HZ         | Outside HZ          | 4612        | 4594        | 4611         |
| WISEP J121756.91+162640.2 A b | 575      | Outside HZ                | Outside HZ         | Outside HZ          | -           | -           | -            |
| CD-35 2722 B b                | 1800     | Outside HZ                | Outside HZ         | Outside HZ          | -           | -           | -            |
| CFHTWIR-Oph 98 b              | 2320     | Outside HZ                | Outside HZ         | Outside HZ          | -           | -           | -            |
| Oph 11 b                      | 2375     | Outside HZ                | Outside HZ         | Outside HZ          | -           | -           | -            |
| HIP 39017 b                   | 7201     | Outside HZ                | Outside HZ         | Outside HZ          | -           | -           | -            |
| HR 8799 b                     | 7205     | Outside HZ                | Outside HZ         | Outside HZ          | -           | -           | -            |
| HR 8799 c                     | 7205     | Outside HZ                | Outside HZ         | Outside HZ          | -           | -           | -            |
| HR 8799 d                     | 7205     | Outside HZ                | Outside HZ         | Outside HZ          | -           | -           | -            |
| HD 169142 b                   | 7246     | Outside HZ                | Outside HZ         | Outside HZ          | -           | -           | -            |
| MWC 758 c                     | 7314     | Outside HZ                | Outside HZ         | Outside HZ          | -           | -           | -            |
| HR 8799 e                     | 7400     | Outside HZ                | Outside HZ         | Outside HZ          | -           | -           | -            |
| 51 Eri b                      | 7422     | Outside HZ                | Outside HZ         | Outside HZ          | -           | -           | -            |
| HD 95086 b                    | 7595     | Outside HZ                | Outside HZ         | Outside HZ          | -           | -           | -            |
| HIP 99770 b                   | 8000     | Outside HZ                | Outside HZ         | Outside HZ          | -           | -           | -            |
| bet Pic d                     | 8039     | Outside HZ                | Outside HZ         | Outside HZ          | -           | -           | -            |
| bet Pic b                     | 8039     | Outside HZ                | Outside HZ         | Outside HZ          | -           | -           | -            |
| HIP 54515 b                   | 8100     | Outside HZ                | Outside HZ         | Outside HZ          | -           | -           | -            |
| HIP 65426 b                   | 8840     | Outside HZ                | Outside HZ         | Outside HZ          | -           | -           | -            |
| HD 135344 A b                 | 9540     | Outside HZ                | Outside HZ         | Outside HZ          | -           | -           | -            |
| AB Aur b                      | 9770     | Outside HZ                | Outside HZ         | Outside HZ          | -           | -           | -            |
| HD 97048 b                    | 10000    | Outside HZ                | Outside HZ         | Outside HZ          | -           | -           | -            |
| HD 100546 b                   | 10500    | Outside HZ                | Outside HZ         | Outside HZ          | -           | -           | -            |
| HIP 78530 b                   | 10500    | Outside HZ                | Outside HZ         | Outside HZ          | -           | -           | -            |
| kap And b                     | 11327    | none: the fit breaks down | Outside HZ         | Outside model range | -           | -           | -            |
| DP Leo b                      | 13500    | none: the fit breaks down | Outside HZ         | Outside model range | -           | -           | -            |
| mu2 Sco b                     | 21700    | none: the fit breaks down | Outside HZ         | Outside model range | -           | -           | -            |
| KOI-55 c                      | 27730    | none: the fit breaks down | Outside HZ         | Outside model range | -           | -           | -            |
| KOI-55 b                      | 27730    | none: the fit breaks down | Outside HZ         | Outside model range | -           | -           | -            |
| V0391 Peg b                   | 29300    | none: the fit breaks down | Outside HZ         | Outside model range | -           | -           | -            |
| 2MASS J19383260+4603591 b     | 29564    | none: the fit breaks down | Outside HZ         | Outside model range | -           | -           | -            |
| NY Vir b                      | 32780    | none: the fit breaks down | Outside HZ         | Outside model range | -           | -           | -            |
| NSVS 14256825 b               | 40000    | none: the fit breaks down | Outside HZ         | Outside model range | -           | -           | -            |
| WISE J033605.05-014350.4 b    | 415      | Insufficient data         | Insufficient data  | Insufficient data   | -           | -           | -            |
| CFBDSIR J145829+101343 b      | 580      | Insufficient data         | Insufficient data  | Insufficient data   | -           | -           | -            |
| HIP 79098 AB b                | 9194     | Insufficient data         | Insufficient data  | Insufficient data   | -           | -           | -            |
| ZTF J1230-2655 b              | 10000    | Insufficient data         | Insufficient data  | Insufficient data   | -           | -           | -            |
| WD 0806-661 b                 | 10393    | Insufficient data         | Insufficient data  | Insufficient data   | -           | -           | -            |
| HIP 77900 b                   | 13646    | Insufficient data         | Insufficient data  | Insufficient data   | -           | -           | -            |
| ZTF J1828+2308 b              | 15900    | Insufficient data         | Insufficient data  | Insufficient data   | -           | -           | -            |
| KIC 10001893 b                | 27500    | Insufficient data         | Insufficient data  | Insufficient data   | -           | -           | -            |
| KIC 10001893 c                | 27500    | Insufficient data         | Insufficient data  | Insufficient data   | -           | -           | -            |
| KIC 10001893 d                | 27500    | Insufficient data         | Insufficient data  | Insufficient data   | -           | -           | -            |
| Kepler-451 c                  | 29564    | Insufficient data         | Insufficient data  | Insufficient data   | -           | -           | -            |
| Kepler-451 d                  | 29564    | Insufficient data         | Insufficient data  | Insufficient data   | -           | -           | -            |
| NY Vir c                      | 32780    | Insufficient data         | Insufficient data  | Insufficient data   | -           | -           | -            |
| NN Ser c                      | 57000    | Insufficient data         | Insufficient data  | Insufficient data   | -           | -           | -            |
| NN Ser d                      | 57000    | Insufficient data         | Insufficient data  | Insufficient data   | -           | -           | -            |

### Ranking

4327 of 4643 ranks change, by a median of 5 places: the model is trained again and every coefficient moves a little. Among planets whose
status did not change, the largest move is 87 places (TOI-2669 b).

- Top 10 and top 50: the same planets as before.
- Left the top 100: WASP-39 b (100 to 102). Entered: TOI-4616 b (102 to 97).
- Heuristic rank (target score): Spearman 0.99999; overlap of the top 10, 50 and 100: 9, 50 and 100.
- The 28 ranked planets that the strict rule moved from `Outside HZ` to `Outside model range`, and so lifted by a median of 170 places, are
  `Outside HZ` again. They now move by at most 14 places, through retraining.
- Strict against revised: Spearman 0.999843; overlap 8, 48 and 97.

The 20 largest moves. The two log-odds columns split the change of the production model's score.

| Planet        | Rank before | Rank revised | Move | Own status, log-odds | Retraining, log-odds | Reason                           |
| ------------- | ----------- | ------------ | ---- | -------------------- | -------------------- | -------------------------------- |
| TOI-4600 c    | 2834        | 3409         | +575 | -2.74                | +0.62                | own status: Inside HZ to Near HZ |
| TOI-2669 b    | 2588        | 2675         | +87  | +0.00                | -0.10                | retrained model only             |
| K2-132 b      | 3389        | 3472         | +83  | +0.00                | +0.01                | retrained model only             |
| HIP 41378 f   | 3731        | 3649         | -82  | +0.00                | +0.56                | retrained model only             |
| Kepler-1514 b | 3734        | 3658         | -76  | +0.00                | +0.57                | retrained model only             |
| TOI-4562 b    | 3584        | 3511         | -73  | +0.00                | +0.55                | retrained model only             |
| K2-39 b       | 3614        | 3687         | +73  | +0.00                | +0.04                | retrained model only             |
| Kepler-553 c  | 2727        | 2657         | -70  | +0.00                | +0.46                | retrained model only             |
| TOI-2088 b    | 2781        | 2717         | -64  | +0.00                | +0.41                | retrained model only             |
| TOI-2180 b    | 3870        | 3807         | -63  | +0.00                | +0.53                | retrained model only             |
| TOI-7041 b    | 3978        | 4039         | +61  | +0.00                | +0.02                | retrained model only             |
| Kepler-16 b   | 2310        | 2250         | -60  | +0.00                | +0.42                | retrained model only             |
| HD 114082 b   | 2731        | 2671         | -60  | +0.00                | +0.42                | retrained model only             |
| Kepler-281 d  | 4179        | 4119         | -60  | +0.00                | +0.58                | retrained model only             |
| TOI-1814 b    | 3454        | 3513         | +59  | +0.00                | +0.07                | retrained model only             |
| TOI-2184 b    | 2889        | 2948         | +59  | +0.00                | +0.04                | retrained model only             |
| TOI-791 c     | 3506        | 3448         | -58  | +0.00                | +0.45                | retrained model only             |
| KOI-3680 b    | 3209        | 3153         | -56  | +0.00                | +0.48                | retrained model only             |
| Kepler-289 c  | 2762        | 2708         | -54  | +0.00                | +0.38                | retrained model only             |
| TOI-4551 b    | 2925        | 2978         | +53  | +0.00                | +0.06                | retrained model only             |

### Target score

|         | Min   | Lower quartile | Median | Upper quartile | Max   |
| ------- | ----- | -------------- | ------ | -------------- | ----- |
| Before  | 22.09 | 43.00          | 46.75  | 52.76          | 86.89 |
| Strict  | 22.09 | 43.02          | 46.76  | 52.76          | 86.89 |
| Revised | 22.09 | 42.98          | 46.75  | 52.76          | 86.89 |

Only the 21 planets in the next table change: 11 by 4.90 up or down because of the coefficients, and 10 by -2.10.

### Every planet whose status changed

A rank of `-` means that the planet is not ranked. WISEP J121756.91+162640.2 A b (575 K) had no status before, because the old code stopped at 1500 K.

| Planet                        | T_eff, K | Before            | Strict              | Revised             | Rank before | Rank strict | Rank revised | Target score before | Target score revised |
| ----------------------------- | -------- | ----------------- | ------------------- | ------------------- | ----------- | ----------- | ------------ | ------------------- | -------------------- |
| TOI-4600 c                    | 5170     | Inside HZ         | Near HZ             | Near HZ             | 2834        | 3608        | 3409         | 58.16               | 53.26                |
| HD 114783 b                   | 5135     | Inside HZ         | Near HZ             | Near HZ             | -           | -           | -            | 69.85               | 64.95                |
| 47 UMa b                      | 5872     | Inside HZ         | Near HZ             | Near HZ             | -           | -           | -            | 69.81               | 64.91                |
| LP 890-9 c                    | 2850     | Near HZ           | Inside HZ           | Inside HZ           | 34          | 10          | 15           | 66.26               | 71.16                |
| GJ 422 b                      | 3323     | Near HZ           | Inside HZ           | Inside HZ           | -           | -           | -            | 71.68               | 76.58                |
| GJ 3378 b                     | 3340     | Near HZ           | Inside HZ           | Inside HZ           | -           | -           | -            | 76.23               | 81.13                |
| GJ 667 C c                    | 3350     | Near HZ           | Inside HZ           | Inside HZ           | -           | -           | -            | 77.09               | 81.99                |
| Gliese 48 b                   | 3450     | Near HZ           | Inside HZ           | Inside HZ           | -           | -           | -            | 74.58               | 79.48                |
| HD 145934 b                   | 4824     | Near HZ           | Inside HZ           | Inside HZ           | -           | -           | -            | 54.77               | 59.67                |
| 55 Cnc f                      | 5198     | Near HZ           | Inside HZ           | Inside HZ           | -           | -           | -            | 66.31               | 71.21                |
| HD 82943 b                    | 5935     | Near HZ           | Inside HZ           | Inside HZ           | -           | -           | -            | 64.08               | 68.98                |
| WISEP J121756.91+162640.2 A b | 575      | Insufficient data | Outside model range | Outside HZ          | -           | -           | -            | 64.27               | 62.17                |
| kap And b                     | 11327    | Insufficient data | Outside model range | Outside model range | -           | -           | -            | 46.38               | 44.28                |
| DP Leo b                      | 13500    | Insufficient data | Outside model range | Outside model range | -           | -           | -            | 44.48               | 42.38                |
| mu2 Sco b                     | 21700    | Insufficient data | Outside model range | Outside model range | -           | -           | -            | 43.47               | 41.37                |
| KOI-55 c                      | 27730    | Insufficient data | Outside model range | Outside model range | -           | -           | -            | 40.21               | 38.11                |
| KOI-55 b                      | 27730    | Insufficient data | Outside model range | Outside model range | -           | -           | -            | 39.16               | 37.06                |
| V0391 Peg b                   | 29300    | Insufficient data | Outside model range | Outside model range | -           | -           | -            | 41.19               | 39.09                |
| 2MASS J19383260+4603591 b     | 29564    | Insufficient data | Outside model range | Outside model range | -           | -           | -            | 44.29               | 42.19                |
| NY Vir b                      | 32780    | Insufficient data | Outside model range | Outside model range | -           | -           | -            | 44.58               | 42.48                |
| NSVS 14256825 b               | 40000    | Insufficient data | Outside model range | Outside model range | -           | -           | -            | 44.38               | 42.28                |

### Evaluation suite

Before / strict / revised. 25 host-grouped folds; the median rank is from leave-one-host-out. The random baseline and small changes of the
baselines come from the new row order, which breaks ties and feeds the random generator.

| Model                                               | AP                       | NDCG@25                  | Precision@10             | Recall@50                | LOHO median rank         |
| --------------------------------------------------- | ------------------------ | ------------------------ | ------------------------ | ------------------------ | ------------------------ |
| Logistic Regression (Variant A - All Features)      | 0.4597 / 0.4087 / 0.4437 | 0.6017 / 0.5546 / 0.5865 | 0.3200 / 0.2800 / 0.3160 | 0.7459 / 0.7429 / 0.7459 | 41.5 / 54.5 / 41.0       |
| Logistic Regression (Variant B - Raw Features Only) | 0.3700 / 0.3360 / 0.3665 | 0.5167 / 0.4842 / 0.5110 | 0.2920 / 0.2400 / 0.2920 | 0.7100 / 0.7075 / 0.7020 | 62.0 / 73.5 / 61.5       |
| Model A (LightGBM - All Features)                   | 0.2673 / 0.2673 / 0.2673 | 0.3988 / 0.3988 / 0.3988 | 0.2240 / 0.2240 / 0.2240 | 0.7634 / 0.7634 / 0.7634 | 61.0 / 70.0 / 68.0       |
| Distance-Only Baseline                              | 0.2555 / 0.2555 / 0.2555 | 0.3701 / 0.3722 / 0.3703 | 0.2480 / 0.2520 / 0.2520 | 0.6148 / 0.6148 / 0.6148 | 61.0 / 61.0 / 61.0       |
| TSM-Only Baseline                                   | 0.2247 / 0.2247 / 0.2247 | 0.3902 / 0.3902 / 0.3902 | 0.2240 / 0.2240 / 0.2240 | 0.5479 / 0.5479 / 0.5479 | 341.0 / 341.0 / 341.0    |
| Heuristic Composite (ExoSignal)                     | 0.2011 / 0.1679 / 0.1992 | 0.3559 / 0.3253 / 0.3532 | 0.1640 / 0.1480 / 0.1640 | 0.5520 / 0.5619 / 0.5520 | 90.0 / 90.0 / 90.0       |
| ESM-Only Baseline                                   | 0.1955 / 0.1955 / 0.1955 | 0.3034 / 0.3034 / 0.3034 | 0.1600 / 0.1600 / 0.1600 | 0.4123 / 0.4123 / 0.4123 | 574.0 / 574.0 / 574.0    |
| Model B (LightGBM - Raw Features Only)              | 0.1912 / 0.1912 / 0.1912 | 0.3243 / 0.3241 / 0.3243 | 0.1520 / 0.1520 / 0.1520 | 0.6771 / 0.6771 / 0.6771 | 102.5 / 102.5 / 102.5    |
| Random Baseline                                     | 0.0104 / 0.0116 / 0.0102 | 0.0025 / 0.0067 / 0.0025 | 0.0000 / 0.0000 / 0.0000 | 0.0702 / 0.0971 / 0.0702 | 2506.0 / 1497.5 / 2102.0 |

## What shipping the artifact takes (phase 2)

A rehearsal in a scratch copy, with the rebuilt files in place of the served ones: `reproduce_artifact.py` prints "Reproduced", and the six tests
that fail today pass. Still to do:

1. Decide about the labels: the pipeline does not build without 15 human-approved ones.
2. Build under a new version name (ADR 0017), register and promote it.
3. Regenerate the golden API responses (nine of them change).
4. Update the metrics in `README.md`, `docs/MODEL_CARD.md` and `docs/ARTIFACT_PROVENANCE.md`.

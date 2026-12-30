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

> This section still describes the strict rule. It is replaced after the new scratch rebuild.

Measured on 2026-12-30: AMD Ryzen 7 8840HS, 32 GB RAM, Windows 11, Python 3.11.15. Before: catalog `v1_2026-10-29` (6451 planets, 4643
ranked). After: a scratch rebuild from the same raw snapshot, `v2_2026-12-30-hz2014`. It is not registered and not in the repository.

### How it was built

`python -m app.pipeline build` **refuses to build**: "Fewer than 15 verified labels exist (found 0)". No label is human-approved. For this
comparison only, the pipeline's steps were run one by one with the 32 unverified labels stored in the served catalog, as
`scripts/reproduce_artifact.py` does. A control run of the old code gave the served catalog again: no rank and no status differs, and
the benchmark tables are identical. All differences below therefore come from this change. All metrics are provisional, like the labels.

### Summary

| Question                                            | Result                                                                 |
| --------------------------------------------------- | ---------------------------------------------------------------------- |
| Planets whose status changed                        | 91: 66 as predicted, and 25 that move from `Insufficient data`         |
| Spearman correlation of `priority_rank`             | 0.9998 over 4643 ranked planets                                        |
| Overlap of the top 10, 50 and 100                   | 8, 48 and 98                                                           |
| Average precision of the production model           | **0.4597 to 0.4087** (95% intervals 0.360-0.569 and 0.317-0.512)       |
| Median leave-one-host-out rank of a labelled planet | **41.5 to 54.5**                                                       |
| Planets that lost `Inside HZ`                       | 7: TRAPPIST-1 e, f and g, bet Pic c, TOI-4600 c, HD 114783 b, 47 UMa b |

### To look at before approving the artifact

1. **TRAPPIST-1 loses its habitable-zone status.** Its star has 2566 K, 34 K below the range. Planets e, f and g were `Inside HZ` and d was
   `Near HZ`. Rank: e 5 to 37, f 10 to 77, g 14 to 152, d 11 to 20. This follows from the decision and is no statement about the planets.
2. **The ranking model gets worse at finding the labelled planets.** Its average precision falls by 0.051. The intervals overlap, and it stays
   the best of the nine models. With the new coefficients alone it is 0.4437, with the new range alone 0.4227: most of the loss
   comes from the range. Seven of the 32 labels are TRAPPIST-1 planets.
3. **28 planets rise without any new information.** They are all the ranked planets that move from `Outside HZ` to `Outside model range`: 25 of hot stars,
   and TRAPPIST-1 b, c and h. A missing status scores 0.30 and `Outside HZ` 0.15. WASP-33 b goes from 25 to 13; WASP-189 b and
   KELT-20 b enter the top 50, although they orbit far too close to their stars for any habitable zone. The rule "exactly like a
   missing value" is the approved one; this is its cost.
4. **LP 890-9 c enters the top 10** (34 to 10): the runaway edge moves inwards and its status goes from `Near HZ` to `Inside HZ`.

### Status counts

| Status              | Before | After | `hz_coefficient_options.py` |
| ------------------- | ------ | ----- | --------------------------- |
| Inside HZ           | 182    | 183   | 183                         |
| Near HZ             | 100    | 94    | 94                          |
| Outside HZ          | 5343   | 5293  | 5293                        |
| Outside model range | 0      | 80    | (none)                      |
| Insufficient data   | 826    | 801   | 881                         |

The script predicts 66 changed planets; the rebuild has 91. The 66 are the same. The script has no word for the new status and counts all 80
planets of stars outside the range as `Insufficient data`: 55 had a position before, and 25 already were `Insufficient data` because the star is outside the
old range too or because its luminosity or the orbit is unknown. These 25 change only their label: no score and no rank follows from it.

### Ranking

`compare_versions` of `app/ml/registry_compare.py`, extended by the top 100. 4445 of 4643 ranks change, by a median of 10 places: the model is
trained again and every coefficient moves a little. Among planets whose status did not change, the largest move is 131 places (Kepler-33 c).

- Left the top 50: TRAPPIST-1 f and g. Entered: WASP-189 b and KELT-20 b.
- Left the top 100: TRAPPIST-1 g and TOI-4409 b. Entered: TOI-1518 b and TOI-2120 b.
- Heuristic rank (target score): Spearman 0.9995; overlap of the top 10, 50 and 100: 7, 48 and 100.

The 20 largest moves. The two log-odds columns split the change of the production model's score. Labelled planets are ranked by their
out-of-fold score, so for them (here the TRAPPIST-1 planets) the split is an indication only.

| Planet       | Rank before | Rank after | Move | Own status, log-odds | Retraining, log-odds | Reason                                        |
| ------------ | ----------- | ---------- | ---- | -------------------- | -------------------- | --------------------------------------------- |
| TOI-4600 c   | 2834        | 3608       | +774 | -2.74                | -0.25                | own status: Inside HZ to Near HZ              |
| TOI-4588 b   | 2797        | 2522       | -275 | +1.17                | -0.06                | own status: Outside HZ to Outside model range |
| HD 56414 b   | 3539        | 3282       | -257 | +1.17                | -0.09                | own status: Outside HZ to Outside model range |
| KOI-13 b     | 1051        | 828        | -223 | +1.17                | +0.10                | own status: Outside HZ to Outside model range |
| TRAPPIST-1 h | 509         | 295        | -214 | +1.17                | -0.42                | own status: Outside HZ to Outside model range |
| HAT-P-69 b   | 948         | 740        | -208 | +1.17                | -0.07                | own status: Outside HZ to Outside model range |
| KELT-21 b    | 933         | 726        | -207 | +1.17                | -0.03                | own status: Outside HZ to Outside model range |
| NGTS-33 b    | 695         | 495        | -200 | +1.17                | -0.01                | own status: Outside HZ to Outside model range |
| HATS-70 b    | 1608        | 1412       | -196 | +1.17                | +0.11                | own status: Outside HZ to Outside model range |
| TOI-1994 b   | 1697        | 1504       | -193 | +1.17                | +0.03                | own status: Outside HZ to Outside model range |
| HAT-P-70 b   | 675         | 484        | -191 | +1.17                | -0.03                | own status: Outside HZ to Outside model range |
| TOI-159 b    | 679         | 489        | -190 | +1.17                | -0.04                | own status: Outside HZ to Outside model range |
| MASCARA-1 b  | 548         | 359        | -189 | +1.17                | -0.07                | own status: Outside HZ to Outside model range |
| KELT-19 A b  | 682         | 499        | -183 | +1.17                | -0.08                | own status: Outside HZ to Outside model range |
| TOI-2497 b   | 2026        | 1846       | -180 | +1.17                | -0.02                | own status: Outside HZ to Outside model range |
| WASP-178 b   | 419         | 259        | -160 | +1.17                | -0.03                | own status: Outside HZ to Outside model range |
| TRAPPIST-1 g | 14          | 152        | +138 | -5.48                | -0.21                | own status: Inside HZ to Outside model range  |
| TOI-1431 b   | 390         | 252        | -138 | +1.17                | -0.08                | own status: Outside HZ to Outside model range |
| KELT-9 b     | 287         | 153        | -134 | +1.17                | -0.01                | own status: Outside HZ to Outside model range |
| Kepler-33 c  | 3355        | 3486       | +131 | +0.00                | -0.29                | retrained model only                          |

### Target score

|        | Min   | Lower quartile | Median | Upper quartile | Max   |
| ------ | ----- | -------------- | ------ | -------------- | ----- |
| Before | 22.09 | 43.00          | 46.75  | 52.76          | 86.89 |
| After  | 22.09 | 43.02          | 46.76  | 52.76          | 86.89 |

Only the 66 planets change. The 20 largest changes (the three planets with +2.62 have no known radius, so the zone weighs more):

| Planet       | Before | After | Change | Status before | Status after        |
| ------------ | ------ | ----- | ------ | ------------- | ------------------- |
| TRAPPIST-1 e | 74.07  | 64.27 | -9.80  | Inside HZ     | Outside model range |
| TRAPPIST-1 f | 73.90  | 64.10 | -9.80  | Inside HZ     | Outside model range |
| TRAPPIST-1 g | 73.38  | 63.58 | -9.80  | Inside HZ     | Outside model range |
| bet Pic c    | 60.16  | 50.36 | -9.80  | Inside HZ     | Outside model range |
| TRAPPIST-1 d | 68.75  | 63.85 | -4.90  | Near HZ       | Outside model range |
| LP 890-9 c   | 66.26  | 71.16 | +4.90  | Near HZ       | Inside HZ           |
| TOI-4600 c   | 58.16  | 53.26 | -4.90  | Inside HZ     | Near HZ             |
| GJ 667 C c   | 77.09  | 81.99 | +4.90  | Near HZ       | Inside HZ           |
| GJ 3378 b    | 76.23  | 81.13 | +4.90  | Near HZ       | Inside HZ           |
| Gliese 48 b  | 74.58  | 79.48 | +4.90  | Near HZ       | Inside HZ           |
| GJ 422 b     | 71.68  | 76.58 | +4.90  | Near HZ       | Inside HZ           |
| HD 114783 b  | 69.85  | 64.95 | -4.90  | Inside HZ     | Near HZ             |
| 47 UMa b     | 69.81  | 64.91 | -4.90  | Inside HZ     | Near HZ             |
| 55 Cnc f     | 66.31  | 71.21 | +4.90  | Near HZ       | Inside HZ           |
| HD 82943 b   | 64.08  | 68.98 | +4.90  | Near HZ       | Inside HZ           |
| HD 145934 b  | 54.77  | 59.67 | +4.90  | Near HZ       | Inside HZ           |
| 51 Eri b     | 59.23  | 61.86 | +2.62  | Outside HZ    | Outside model range |
| MWC 758 c    | 53.04  | 55.67 | +2.62  | Outside HZ    | Outside model range |
| HD 100546 b  | 50.81  | 53.43 | +2.62  | Outside HZ    | Outside model range |
| TRAPPIST-1 c | 63.76  | 65.86 | +2.10  | Outside HZ    | Outside model range |

### Evaluation suite

Before / after. 25 host-grouped folds; the median rank is from leave-one-host-out. The random baseline and small changes of the baselines
come from the new row order, which breaks ties and feeds the random generator.

| Model                                               | AP              | NDCG@25         | Precision@10    | Recall@50       | LOHO median rank |
| --------------------------------------------------- | --------------- | --------------- | --------------- | --------------- | ---------------- |
| Logistic Regression (Variant A - All Features)      | 0.4597 / 0.4087 | 0.6017 / 0.5546 | 0.3200 / 0.2800 | 0.7459 / 0.7429 | 41.5 / 54.5      |
| Logistic Regression (Variant B - Raw Features Only) | 0.3700 / 0.3360 | 0.5167 / 0.4842 | 0.2920 / 0.2400 | 0.7100 / 0.7075 | 62.0 / 73.5      |
| Model A (LightGBM - All Features)                   | 0.2673 / 0.2673 | 0.3988 / 0.3988 | 0.2240 / 0.2240 | 0.7634 / 0.7634 | 61.0 / 70.0      |
| Distance-Only Baseline                              | 0.2555 / 0.2555 | 0.3701 / 0.3722 | 0.2480 / 0.2520 | 0.6148 / 0.6148 | 61.0 / 61.0      |
| TSM-Only Baseline                                   | 0.2247 / 0.2247 | 0.3902 / 0.3902 | 0.2240 / 0.2240 | 0.5479 / 0.5479 | 341.0 / 341.0    |
| ESM-Only Baseline                                   | 0.1955 / 0.1955 | 0.3034 / 0.3034 | 0.1600 / 0.1600 | 0.4123 / 0.4123 | 574.0 / 574.0    |
| Model B (LightGBM - Raw Features Only)              | 0.1912 / 0.1912 | 0.3243 / 0.3241 | 0.1520 / 0.1520 | 0.6771 / 0.6771 | 102.5 / 102.5    |
| Heuristic Composite (ExoSignal)                     | 0.2011 / 0.1679 | 0.3559 / 0.3253 | 0.1640 / 0.1480 | 0.5520 / 0.5619 | 90.0 / 90.0      |
| Random Baseline                                     | 0.0104 / 0.0116 | 0.0025 / 0.0067 | 0.0000 / 0.0000 | 0.0702 / 0.0971 | 2506.0 / 1497.5  |

### Every planet whose status changed

A rank of `-` means that the planet is not ranked, because it is not eligible for transmission spectroscopy.

| Planet                        | T_eff, K | Before            | After               | Rank before | Rank after | Target score before | Target score after |
| ----------------------------- | -------- | ----------------- | ------------------- | ----------- | ---------- | ------------------- | ------------------ |
| TOI-4600 c                    | 5170     | Inside HZ         | Near HZ             | 2834        | 3608       | 58.16               | 53.26              |
| HD 114783 b                   | 5135     | Inside HZ         | Near HZ             | -           | -          | 69.85               | 64.95              |
| 47 UMa b                      | 5872     | Inside HZ         | Near HZ             | -           | -          | 69.81               | 64.91              |
| TRAPPIST-1 e                  | 2566     | Inside HZ         | Outside model range | 5           | 37         | 74.07               | 64.27              |
| TRAPPIST-1 f                  | 2566     | Inside HZ         | Outside model range | 10          | 77         | 73.90               | 64.10              |
| TRAPPIST-1 g                  | 2566     | Inside HZ         | Outside model range | 14          | 152        | 73.38               | 63.58              |
| bet Pic c                     | 8039     | Inside HZ         | Outside model range | -           | -          | 60.16               | 50.36              |
| LP 890-9 c                    | 2850     | Near HZ           | Inside HZ           | 34          | 10         | 66.26               | 71.16              |
| GJ 667 C c                    | 3350     | Near HZ           | Inside HZ           | -           | -          | 77.09               | 81.99              |
| GJ 3378 b                     | 3340     | Near HZ           | Inside HZ           | -           | -          | 76.23               | 81.13              |
| Gliese 48 b                   | 3450     | Near HZ           | Inside HZ           | -           | -          | 74.58               | 79.48              |
| GJ 422 b                      | 3323     | Near HZ           | Inside HZ           | -           | -          | 71.68               | 76.58              |
| 55 Cnc f                      | 5198     | Near HZ           | Inside HZ           | -           | -          | 66.31               | 71.21              |
| HD 82943 b                    | 5935     | Near HZ           | Inside HZ           | -           | -          | 64.08               | 68.98              |
| HD 145934 b                   | 4824     | Near HZ           | Inside HZ           | -           | -          | 54.77               | 59.67              |
| TRAPPIST-1 d                  | 2566     | Near HZ           | Outside model range | 11          | 20         | 68.75               | 63.85              |
| WASP-33 b                     | 7430     | Outside HZ        | Outside model range | 25          | 13         | 47.89               | 49.99              |
| TRAPPIST-1 b                  | 2566     | Outside HZ        | Outside model range | 30          | 17         | 63.24               | 65.34              |
| TRAPPIST-1 c                  | 2566     | Outside HZ        | Outside model range | 33          | 19         | 63.76               | 65.86              |
| WASP-189 b                    | 8000     | Outside HZ        | Outside model range | 94          | 47         | 45.66               | 47.76              |
| KELT-20 b                     | 8720     | Outside HZ        | Outside model range | 96          | 46         | 42.39               | 44.49              |
| TOI-1518 b                    | 7299     | Outside HZ        | Outside model range | 188         | 100        | 41.36               | 43.46              |
| MASCARA-4 b                   | 7800     | Outside HZ        | Outside model range | 261         | 140        | 40.73               | 42.83              |
| KELT-17 b                     | 7454     | Outside HZ        | Outside model range | 283         | 159        | 40.17               | 42.27              |
| KELT-9 b                      | 9270     | Outside HZ        | Outside model range | 287         | 153        | 42.53               | 44.63              |
| TOI-1431 b                    | 7690     | Outside HZ        | Outside model range | 390         | 252        | 42.08               | 44.18              |
| WASP-178 b                    | 9360     | Outside HZ        | Outside model range | 419         | 259        | 36.86               | 38.96              |
| TRAPPIST-1 h                  | 2566     | Outside HZ        | Outside model range | 509         | 295        | 58.62               | 60.72              |
| MASCARA-1 b                   | 7490     | Outside HZ        | Outside model range | 548         | 359        | 41.50               | 43.60              |
| HAT-P-70 b                    | 8450     | Outside HZ        | Outside model range | 675         | 484        | 38.12               | 40.22              |
| TOI-159 b                     | 7287     | Outside HZ        | Outside model range | 679         | 489        | 40.52               | 42.62              |
| KELT-19 A b                   | 7500     | Outside HZ        | Outside model range | 682         | 499        | 39.12               | 41.22              |
| NGTS-33 b                     | 7437     | Outside HZ        | Outside model range | 695         | 495        | 38.99               | 41.09              |
| KELT-21 b                     | 7598     | Outside HZ        | Outside model range | 933         | 726        | 36.85               | 38.95              |
| HAT-P-69 b                    | 7394     | Outside HZ        | Outside model range | 948         | 740        | 37.88               | 39.98              |
| KOI-13 b                      | 7650     | Outside HZ        | Outside model range | 1051        | 828        | 38.40               | 40.50              |
| HATS-70 b                     | 7930     | Outside HZ        | Outside model range | 1608        | 1412       | 32.75               | 34.85              |
| TOI-1994 b                    | 7700     | Outside HZ        | Outside model range | 1697        | 1504       | 34.60               | 36.70              |
| TOI-2497 b                    | 7360     | Outside HZ        | Outside model range | 2026        | 1846       | 38.39               | 40.49              |
| TOI-4588 b                    | 7746     | Outside HZ        | Outside model range | 2797        | 2522       | 44.28               | 46.38              |
| HD 56414 b                    | 8500     | Outside HZ        | Outside model range | 3539        | 3282       | 41.38               | 43.48              |
| Kepler-462 b                  | 7500     | Outside HZ        | Outside model range | 4539        | 4477       | 44.53               | 46.63              |
| Kepler-1115 b                 | 8480     | Outside HZ        | Outside model range | 4579        | 4551       | 39.01               | 41.11              |
| Kepler-462 c                  | 7500     | Outside HZ        | Outside model range | 4612        | 4594       | 41.39               | 43.49              |
| 51 Eri b                      | 7422     | Outside HZ        | Outside model range | -           | -          | 59.23               | 61.86              |
| CD-35 2722 B b                | 1800     | Outside HZ        | Outside model range | -           | -          | 58.99               | 61.09              |
| HR 8799 b                     | 7205     | Outside HZ        | Outside model range | -           | -          | 53.74               | 55.84              |
| HR 8799 c                     | 7205     | Outside HZ        | Outside model range | -           | -          | 53.68               | 55.78              |
| MWC 758 c                     | 7314     | Outside HZ        | Outside model range | -           | -          | 53.04               | 55.67              |
| bet Pic d                     | 8039     | Outside HZ        | Outside model range | -           | -          | 50.96               | 53.06              |
| HD 100546 b                   | 10500    | Outside HZ        | Outside model range | -           | -          | 50.81               | 53.43              |
| HR 8799 d                     | 7205     | Outside HZ        | Outside model range | -           | -          | 49.56               | 51.66              |
| Oph 11 b                      | 2375     | Outside HZ        | Outside model range | -           | -          | 49.56               | 51.66              |
| HR 8799 e                     | 7400     | Outside HZ        | Outside model range | -           | -          | 48.87               | 50.97              |
| HIP 99770 b                   | 8000     | Outside HZ        | Outside model range | -           | -          | 48.52               | 50.62              |
| CFHTWIR-Oph 98 b              | 2320     | Outside HZ        | Outside model range | -           | -          | 48.44               | 50.54              |
| bet Pic b                     | 8039     | Outside HZ        | Outside model range | -           | -          | 47.61               | 49.71              |
| HIP 39017 b                   | 7201     | Outside HZ        | Outside model range | -           | -          | 47.58               | 49.68              |
| HD 95086 b                    | 7595     | Outside HZ        | Outside model range | -           | -          | 47.01               | 49.11              |
| HD 169142 b                   | 7246     | Outside HZ        | Outside model range | -           | -          | 46.47               | 48.57              |
| HIP 54515 b                   | 8100     | Outside HZ        | Outside model range | -           | -          | 45.85               | 47.95              |
| HD 135344 A b                 | 9540     | Outside HZ        | Outside model range | -           | -          | 44.15               | 46.25              |
| HIP 65426 b                   | 8840     | Outside HZ        | Outside model range | -           | -          | 41.08               | 43.18              |
| AB Aur b                      | 9770     | Outside HZ        | Outside model range | -           | -          | 39.64               | 41.74              |
| HD 97048 b                    | 10000    | Outside HZ        | Outside model range | -           | -          | 39.52               | 41.62              |
| HIP 78530 b                   | 10500    | Outside HZ        | Outside model range | -           | -          | 38.26               | 40.36              |
| WISEP J121756.91+162640.2 A b | 575      | Insufficient data | Outside model range | -           | -          | 64.27               | 64.27              |
| CFBDSIR J145829+101343 b      | 580      | Insufficient data | Outside model range | -           | -          | 51.21               | 51.21              |
| WD 0806-661 b                 | 10393    | Insufficient data | Outside model range | -           | -          | 47.52               | 47.52              |
| kap And b                     | 11327    | Insufficient data | Outside model range | -           | -          | 46.38               | 46.38              |
| ZTF J1230-2655 b              | 10000    | Insufficient data | Outside model range | -           | -          | 45.09               | 45.09              |
| HIP 77900 b                   | 13646    | Insufficient data | Outside model range | -           | -          | 45.07               | 45.07              |
| NY Vir b                      | 32780    | Insufficient data | Outside model range | -           | -          | 44.58               | 44.58              |
| DP Leo b                      | 13500    | Insufficient data | Outside model range | -           | -          | 44.48               | 44.48              |
| NSVS 14256825 b               | 40000    | Insufficient data | Outside model range | -           | -          | 44.38               | 44.38              |
| 2MASS J19383260+4603591 b     | 29564    | Insufficient data | Outside model range | -           | -          | 44.29               | 44.29              |
| mu2 Sco b                     | 21700    | Insufficient data | Outside model range | -           | -          | 43.47               | 43.47              |
| ZTF J1828+2308 b              | 15900    | Insufficient data | Outside model range | -           | -          | 43.13               | 43.13              |
| V0391 Peg b                   | 29300    | Insufficient data | Outside model range | -           | -          | 41.19               | 41.19              |
| HIP 79098 AB b                | 9194     | Insufficient data | Outside model range | -           | -          | 40.95               | 40.95              |
| Kepler-451 c                  | 29564    | Insufficient data | Outside model range | -           | -          | 40.54               | 40.54              |
| KOI-55 c                      | 27730    | Insufficient data | Outside model range | -           | -          | 40.21               | 40.21              |
| Kepler-451 d                  | 29564    | Insufficient data | Outside model range | -           | -          | 40.07               | 40.07              |
| KOI-55 b                      | 27730    | Insufficient data | Outside model range | -           | -          | 39.16               | 39.16              |
| WISE J033605.05-014350.4 b    | 415      | Insufficient data | Outside model range | -           | -          | 39.13               | 39.13              |
| NY Vir c                      | 32780    | Insufficient data | Outside model range | -           | -          | 38.11               | 38.11              |
| KIC 10001893 b                | 27500    | Insufficient data | Outside model range | -           | -          | 30.21               | 30.21              |
| KIC 10001893 c                | 27500    | Insufficient data | Outside model range | -           | -          | 30.18               | 30.18              |
| KIC 10001893 d                | 27500    | Insufficient data | Outside model range | -           | -          | 29.99               | 29.99              |
| NN Ser c                      | 57000    | Insufficient data | Outside model range | -           | -          | 25.04               | 25.04              |
| NN Ser d                      | 57000    | Insufficient data | Outside model range | -           | -          | 23.55               | 23.55              |

## What shipping the artifact takes (phase 2)

A rehearsal in a scratch copy, with the rebuilt files in place of the served ones: `reproduce_artifact.py` prints "Reproduced", and the six tests
that fail today pass. Still to do:

1. Decide about the labels: the pipeline does not build without 15 approved ones.
2. Build under a new version name (ADR 0017), register and promote it.
3. Regenerate the golden API responses (nine of them change).
4. Change `test_golden_trappist_1_e`: it asserts that TRAPPIST-1 e is `Inside HZ`.
5. Update the metrics in `README.md`, `docs/MODEL_CARD.md` and `docs/ARTIFACT_PROVENANCE.md`.

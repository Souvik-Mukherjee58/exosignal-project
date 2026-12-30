# Review: the habitable-zone coefficients and temperature range

Status: decided on 2026-12-30: all rows from the 2014 paper, range 2600-7200 K. See [hz-kopparapu-2014.md](hz-kopparapu-2014.md).
The text below is the evidence as it was on 2026-12-28; "the code" means the code before that decision.

## What is wrong

The code cites Kopparapu et al. (2013), Table 3. Its numbers come from more than one place:

- the Recent Venus row is Table 1 of the **2014** follow-up paper;
- the other three rows match neither that table nor the arXiv versions of the 2013 paper;
- the code accepts stars of 1500-15000 K; both papers give their fits for 2600-7200 K.

An erratum to the 2013 paper exists. It may be the source of the other three rows, but it could not be read here.

## Sources

| Source                                                      | Read? | Where                                                       |
| ----------------------------------------------------------- | ----- | ----------------------------------------------------------- |
| Kopparapu et al. 2013, arXiv 1301.6674**v1** (28 Jan 2013)  | yes   | Table 3, PDF page 26                                        |
| Kopparapu et al. 2013, arXiv 1301.6674**v2**                | yes   | Table 3, PDF page 27; the same numbers as v1                |
| Kopparapu et al. 2013, published version, ApJ 765, 131      | no    | the publisher refused automated access (HTTP 403)           |
| Erratum, ApJ 770, 82 (2013), doi:10.1088/0004-637X/770/1/82 | no    | the publisher (HTTP 403) and HAL refused automated access   |
| Kopparapu et al. 2014, arXiv 1404.5292**v2** (12 May 2014)  | yes   | Table 1, 1 Earth mass, PDF page 12; range on PDF pages 1, 9 |

## Every coefficient

S_eff = S_eff,sun + a T + b T² + c T³ + d T⁴, with T = T_eff - 5780 K. **Bold**: the code equals this source.

| Edge               | Coefficient | Code        | arXiv 2013, Table 3 (v1 and v2) | arXiv 2014, Table 1 |
| ------------------ | ----------- | ----------- | ------------------------------- | ------------------- |
| Recent Venus       | S_eff,sun   | 1.776       | 1.7753                          | **1.776**           |
|                    | a           | 2.136e-4    | 1.4316e-4                       | **2.136e-4**        |
|                    | b           | 2.533e-8    | 2.9875e-9                       | **2.533e-8**        |
|                    | c           | -1.332e-11  | -7.5702e-12                     | **-1.332e-11**      |
|                    | d           | -3.097e-15  | -1.1635e-15                     | **-3.097e-15**      |
| Runaway greenhouse | S_eff,sun   | 1.0385      | 1.0512                          | 1.107               |
|                    | a           | 1.2456e-4   | 1.3242e-4                       | 1.332e-4            |
|                    | b           | 1.4612e-8   | 1.5418e-8                       | 1.58e-8             |
|                    | c           | -7.6345e-12 | -7.9895e-12                     | -8.308e-12          |
|                    | d           | -1.7511e-15 | -1.8328e-15                     | -1.931e-15          |
| Maximum greenhouse | S_eff,sun   | 0.3507      | 0.3438                          | 0.356               |
|                    | a           | 5.9578e-5   | 5.8942e-5                       | 6.171e-5            |
|                    | b           | 1.6707e-9   | 1.6558e-9                       | 1.698e-9            |
|                    | c           | -3.0058e-12 | -3.0045e-12                     | -3.198e-12          |
|                    | d           | -5.5064e-16 | -5.2983e-16                     | -5.575e-16          |
| Early Mars         | S_eff,sun   | 0.3207      | 0.3179                          | 0.32                |
|                    | a           | 5.4471e-5   | 5.4513e-5                       | 5.547e-5            |
|                    | b           | 1.5275e-9   | 1.5313e-9                       | 1.526e-9            |
|                    | c           | -2.7109e-12 | -2.7786e-12                     | -2.874e-12          |
|                    | d           | -4.9364e-16 | -4.8997e-16                     | -5.011e-16          |

## The two questions, and what each answer changes

`cd backend && python ../scripts/hz_coefficient_options.py`, 2026-12-28, catalog v1_2026-10-29 (6451 planets), Python 3.11.15.
With today's values the script reproduces the stored `hz_status` of all 6451 planets.

| Option                                      | Inside HZ | Near HZ | Outside HZ | Insufficient data | Planets that change |
| ------------------------------------------- | --------- | ------- | ---------- | ----------------- | ------------------- |
| as it is                                    | 182       | 100     | 5343       | 826               | 0                   |
| runaway row from arXiv 2013 only            | 182       | 100     | 5343       | 826               | **0**               |
| range 2600-7200 K only                      | 178       | 99      | 5293       | 881               | **55**              |
| all rows from arXiv 2013                    | 183       | 103     | 5339       | 826               | 7                   |
| all rows from arXiv 2013, range 2600-7200 K | 179       | 102     | 5289       | 881               | 62                  |
| all rows from arXiv 2014                    | 187       | 95      | 5343       | 826               | 11                  |
| all rows from arXiv 2014, range 2600-7200 K | 183       | 94      | 5293       | 881               | 66                  |

1. **Is the runaway-greenhouse constant 1.0385 or 1.0512?** Using the arXiv 2013 row moves the Sun's inner edge from 0.9813 to
   0.9753 AU. No planet changes status, but stored edges do. This row alone would not fix the mix of sources.
2. **Should the range be 1500-15000 K or 2600-7200 K?** With the papers' range, 55 planets lose their status and become
   "Insufficient data": 4 are Inside HZ today, 1 is Near HZ and 50 are Outside HZ.

`hz_status` is also an input of the ranking model (`hz_proximity_score`) and of the target score. Any change therefore needs a
rebuilt catalog and model, and ranks can move. That effect was not computed.

## To decide

1. Read the erratum's Table 3 and compare it with the code's last three rows.
2. Choose **one** source for all four rows, and the temperature range.
3. Change the values in one commit with a rebuilt catalog, then update `tests/test_hz_values_recorded.py` and the citation.

`tests/test_hz_values_recorded.py` only recorded the values of 2026-12-28. Since the decision it holds them against the paper.

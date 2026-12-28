# One source for the habitable-zone polynomial, and a clear error for Git LFS pointers

Status: implemented (2026-12-28). Owner: backend.

## Problem

1. The habitable-zone coefficients were written twice: in `app/habitable_zone.py` (dashboard) and inside
   `FeatureEngineering.add_habitable_zone` (catalog build). Correcting one copy would make the two disagree.
2. In a clone without `git lfs pull`, `planets.parquet` is a 130-byte text pointer. The app then stopped with DuckDB's "No magic
   bytes found at end of file", and tests failed one by one with parse or hash errors.

## Options

| Question            | Options                                                   | Decision                                                                                                              |
| ------------------- | --------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------- |
| Where the values go | keep them in the class; or a module with only the formula | `app/habitable_zone.py`: it already has the formula and needs only NumPy                                              |
| Where to detect     | in every reader; or where a version's files are resolved  | `ActiveArtifact.file`: startup, promotion and the scripts all go through it                                           |
| How tests report it | each test fails with the message; or the run stops        | the run stops before collection: several test modules read the catalog when imported, so most of the suite cannot run |

## Decision

- `add_habitable_zone` calls `effective_fluxes` and uses `TEFF_MIN` and `TEFF_MAX`. No value changed: tests compare the 20
  coefficients, the fluxes at 100,001 temperatures and the catalog's two edge columns bit for bit with the previous code.
- `is_lfs_pointer` reads the first bytes of the file. The error names the file, the version and `git lfs pull`.

## Failure modes

| Failure                                         | Effect                                                                             |
| ----------------------------------------------- | ---------------------------------------------------------------------------------- |
| Someone adds the coefficients to a second place | the test catches a copy in `feature_engineering.py` only                           |
| Git LFS changes its pointer format              | the check misses it and the old error returns                                      |
| A new LFS file outside `artifacts/*/*.parquet`  | the test-run check does not cover it; `.gitattributes` tracks only `*.parquet` now |

## Open question for a maintainer: the values themselves

This change keeps the values as they were. They are **not** the ones printed in Table 3 of the paper's arXiv version 2
(1301.6674v2, read on 2026-12-28). For example:

| Value                         | Code         | arXiv v2 Table 3 |
| ----------------------------- | ------------ | ---------------- |
| Recent Venus, S_eff_sun       | 1.776        | 1.7753           |
| Recent Venus, a               | 2.136e-4     | 1.4316e-4        |
| Runaway greenhouse, S_eff_sun | 1.0385       | 1.0512           |
| Maximum greenhouse, S_eff_sun | 0.3507       | 0.3438           |
| Early Mars, S_eff_sun         | 0.3207       | 0.3179           |
| Valid temperatures            | 1500-15000 K | 2600-7200 K      |

The journal later published an erratum (ApJ 770, 82, 2013). Its table was not read here, so whether the code follows the
erratum is unknown. Someone should compare the code with it.

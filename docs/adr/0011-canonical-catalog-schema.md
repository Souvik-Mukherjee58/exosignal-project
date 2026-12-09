# ADR 0011: One declared schema for the served catalog; no column guessing

- **Status**: Accepted by the project owner on 2026-12-09; implemented on `main` in 8e81b49
- **Date**: 2026-12-09
- **Decider**: the project owner

## Context

The API and query layers guessed which catalog column existed. `mappers._first_number(row, a, b)` returned the first
present value of two columns; `query_engine` chose filter, sort and select columns with `if c in table_cols`; older
artifacts were served through derivations (`is_transiting` for `eligible_for_transmission`, radius thresholds for
`kempton_size_class`). Only one artifact exists, `v1_2026-10-29`, and it has every column, so each guess took the
same branch on every request, and the other branches served artifacts that do not exist.

The fallback pairs were measured on the committed catalog (6451 rows; `np.isclose` rtol 1e-9, atol 1e-9 for
numbers, exact for flags and text, null equal to null):

| columns                                                  | rows that differ          | what they are                                                  |
| -------------------------------------------------------- | ------------------------- | -------------------------------------------------------------- |
| `priority_score` / `ml_priority_score`                   | 0                         | the same array, written twice (`ltr_model.py` `score_catalog`) |
| `priority_rank` / `ml_rank` / `oof_ml_rank`              | 0                         | the same ranks, written three times                            |
| `target_priority_score` / `heuristic_habitability_score` | 0                         | a copy of the heuristic score                                  |
| `already_observed_jwst` / `is_jwst_target`               | 0                         | the same label array (`ground_truth.py`)                       |
| `unobserved_rank` / `priority_rank`                      | 4611 of 4611, by up to 32 | different scales: unobserved planets only, or all eligible     |
| `in_sample_priority_score` / `priority_score`            | 32, by up to 93.3 points  | in-sample vs out-of-fold for labelled planets                  |
| `eligible_for_transmission` / `is_transiting`            | 172                       | different definitions                                          |

No catalog column has ever been renamed: there is no old name to translate.

## Decision

1. **One declared schema.** `app/catalog_schema.py` declares `CATALOG_SCHEMA` (a `pyarrow.Schema`): the 70 columns
   of the committed `planets.parquet`, in its order and with the types pyarrow reads, all required; plus
   `mass_source` (string) and `mass_is_estimated` (bool), optional by design. Every column is nullable, as the file
   declares it, except `planet_name`, which is non-null and unique (measured: no null, no repeat).
2. **Checked once, at load.** `conform_catalog` refuses a missing required column, a column the schema does not
   declare, a column of another type, a null or repeated `planet_name`, and a duplicate group whose columns differ
   on any row (the tolerance above). It adds an absent optional column as a typed all-null column and never
   changes a value. The engine reads the file into Arrow (DuckDB's reader: an unreadable file stays a
   `duckdb.Error`; its Arrow types equal pyarrow's, measured), conforms it, registers it and creates the table from
   it. The table's DuckDB types equal those `read_parquet` gave, column by column (a test keeps it so).
3. **A schema error stops startup.** `CatalogSchemaError` (a `RuntimeError`) is raised from the lifespan like
   `ArtifactResolutionError` (ADR 0009), logged as `Refusing to start: ...`. It used to leave the app running with
   `/ready` at 503. Messages name the version and the columns, never a path.
4. **Duplicates are not renames.** Both names of each duplicate group stay required, because the API returns both
   fields; a missing twin is refused like any required column. Filling it from the other would accept an older
   artifact through the back door. The readers use one name per group, the canonical one:
   - `priority_score` (not `ml_priority_score`): the "One Score" the API serves as its priority, and the field the
     recommendations return.
   - `priority_rank` (not `ml_rank`, `oof_ml_rank`): the rank of that score among eligible planets, the "One Rank".
   - `target_priority_score` (not `heuristic_habitability_score`): the name the heuristic scorer writes
     (`priority_scorer.py`); the other is a copy made later, in `score_catalog`.
   - `already_observed_jwst` (not `is_jwst_target`): the name the ranker uses to separate observed from unobserved
     planets; both hold the same, still unverified, label.
5. **Different quantities stay different.** The recommendation rank reads two quantities on purpose, through one
   named, documented rule: `mappers.rank_for_response` (`unobserved_rank`, else `priority_rank`). The model check's
   fallback from `in_sample_priority_score` to `priority_score` stays in `model_consistency`: it is a function on any
   DataFrame, its older-shape test calls it directly, and the served catalog always has the column.
6. **No adapter.** There is no `LegacyColumnAdapter`: with no renamed column, its map would be empty. If an artifact
   ever renames a column, the adapter is added then, with a test, and applied before the schema check.
7. **Guarded.** A static test scans `app/api` and `app/services` and fails on `_first_number`, `in table_cols`,
   `in self.columns`, `.get(A, <B>)`, `.get(A) or .get(B)`, one call naming two catalog columns, and a conditional
   expression falling back from one column to another. Exceptions: `rank_for_response`, and
   `services/data_cleaning.py`, which cleans the raw archive download at build time and never reads the catalog.

## Known defects

- **Recommendation ranks repeat when observed planets are included.** `GET
/api/v1/recommendations?exclude_observed=false&limit=100` (measured 2026-12-09): 22 observed planets show their
  rank among all eligible planets, the others their rank among unobserved ones, so 20 rank values appear twice; rank
  1 is shared by HD 209458 b and AU Mic b. The default (`exclude_observed=true`) is unaffected. Kept unchanged here,
  because fixing it changes the API; Prompt 9b decides the fix. **Fixed in a8f39b4** (decision D1, option A): with
  observed planets included, every row shows `priority_rank`, so ranks are unique and increasing
  (`tests/test_recommendation_ranks.py`); the default response is unchanged.

## Consequences

- An artifact without any schema column (including `eligible_for_transmission`, `kempton_size_class` or a duplicate
  twin), with an extra column, or with a changed type is refused at startup. The pipeline writes all of them; a new
  column means a schema change, reviewed like any other.
- The golden responses, the OpenAPI snapshot and the route snapshot are unchanged.
- The test of an older artifact (`test_schema_validation.py`) now expects a refusal naming each missing column,
  where it expected the artifact to be served.

## Alternatives rejected

- **A `LegacyColumnAdapter` with an empty map**: code with nothing to do, and an invitation to add fallbacks.
- **Fill a missing twin from the other**: an older artifact would be served without anyone deciding it.
- **Drop the duplicate columns**: the API returns both fields; removing a stored twin is a pipeline and artifact
  change, not a reader change.
- **Explicit SQL aliases instead of a checked Arrow table**: they rename but check no type, no uniqueness and no
  duplicate equality.

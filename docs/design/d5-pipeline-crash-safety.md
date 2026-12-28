# D5: Pipeline crash safety and repeatable builds

Status: implemented (2026-12-28). Owner: data pipeline. Decision record: ADR 0017.

## Problem

`python -m app.pipeline build` wrote file by file into `artifacts/<version>/`.

1. **A killed build left a half-written version directory**, with a cut `ltr_model.joblib` or `planets.parquet`.
2. **A killed build could destroy the live version.** The default version name is the date, so a second build on the day
   of a release wrote over the files being served. The next restart then loaded a cut file, or refused to start.
3. **The same input gave different bytes.** `model.joblib` differed between two builds, so nobody could check a rebuild
   by its hash.

Cause of 3: scikit-learn 1.5.2 does not initialise all the memory of a tree node. The padding bytes and, in the isolation
forest, the `missing_go_to_left` flag hold whatever was in memory, and joblib writes them to the file.

## Options

| Option                                                  | Trade-off                                                                     |
| ------------------------------------------------------- | ----------------------------------------------------------------------------- |
| **Build aside, rename the finished directory** (chosen) | one atomic step; needs the build directory on the same volume                 |
| Write in place, then a "complete" marker                | every reader must check the marker; the live version can still be overwritten |
| Atomic replace per file                                 | each file is whole, but a killed build mixes files of two builds              |
| Always generate a unique version name                   | never overwrites, but a retry after a crash leaves one more version each time |

For equal bytes: clear the uninitialised memory before saving (chosen), or compare everything except `model.joblib`, which
would leave the one file that is unpickled unchecked.

## Decision

1. The build writes to `artifacts/.build/<version>-<random>/`. One lock allows one build at a time per artifacts directory.
2. Every file is synced to disk, then one rename makes the directory `artifacts/<version>/`.
3. A version never changes once it exists. Building it again from the same input keeps the first build. From other input the
   build stops with `VersionExists`, and nothing changes.
4. `manifest.json` gains `files`: the SHA-256 of every file except the two records of the build itself (`manifest.json`,
   `registry_entry.json`), which hold timestamps.
5. The anomaly model clears the unused node memory before saving. The model never reads it (its forest accepts no missing
   values), and a test checks that the scores are unchanged.
6. Registration and promotion stay as in D2. They run after the rename.

The root copies of the reports are replaced atomically, one file at a time. They are for reading; nothing is served from
them.

## Failure modes

| Killed or failing at                  | State on disk                                    | What to do                           |
| ------------------------------------- | ------------------------------------------------ | ------------------------------------ |
| Before the rename                     | live version unchanged; leftovers in `.build/`   | run the build again; it removes them |
| After the rename, before registration | new version complete, not registered, not active | run the build again                  |
| After registration, before promotion  | registered, not active                           | run the build again, or promote it   |
| During promotion                      | recovered by the registry (ADR 0008)             | nothing                              |
| A second build starts meanwhile       | `BuildInProgress`; the first continues           | wait                                 |
| Same version, other input             | `VersionExists`; nothing changes                 | build with another `--version`       |

Limits:

- A version built before this change has a `model.joblib` with random bytes in it, so building it again under the same name
  is refused even from the same input.
- Equal bytes are promised for the same input, code, library versions and platform, when each build is its own process, as
  `python -m app.pipeline build` is. A build started inside a process that has already done other work can write the same
  model a few bytes differently: pickle stores two equal strings once or twice, depending on whether they are one object in
  memory. Such a rebuild is refused, not published.
- Power loss is not tested. The tests kill the process; the syncs cover power loss by design.

## Before and after

`tests/test_pipeline_crashes.py` runs the real pipeline on the test fixture in a child process and kills it with an
immediate exit. The ranking benchmark is replaced by a recorded report: it takes 14.23 s of a 15.26 s build and writes no
file.

| Test                                                            | `main`                      | This change |
| --------------------------------------------------------------- | --------------------------- | ----------- |
| Killed at 7 points while building a new version, then run again | 7 of 7 fail                 | pass        |
| Killed at 3 points while rebuilding the live version            | 3 of 3 fail                 | pass        |
| Rebuilt from the same input: same bytes                         | fails (`model.joblib`)      | passes      |
| Rebuilt from other input                                        | overwrites the live version | refused     |

Measured 2026-12-28 on an AMD Ryzen 7 8840HS, 32 GB RAM, Windows 11, Python 3.11.15.

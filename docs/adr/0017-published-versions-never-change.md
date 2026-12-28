# ADR 0017: A published artifact version never changes

- **Status**: Proposed; accepted when the pull request is merged
- **Date**: 2026-12-28
- **Design**: `docs/design/d5-pipeline-crash-safety.md`

## Context

The pipeline wrote directly into `artifacts/<version>/`, and the default version name is the date. A second build on the
day of a release therefore overwrote the version being served, and a killed build left it half-written.

## Decision

- A build is written aside and becomes a version in one rename.
- Building an existing version again from the same input changes nothing. From other input it is refused.
- `manifest.json` records the SHA-256 of the version's files under `files`.
- The anomaly model is saved without uninitialised memory, so the same input gives the same bytes.

## Consequences

- A version name always means one set of files, so a rollback returns exactly what was served before.
- To build twice in one day from different data, pass `--version`.
- Versions built before this change cannot be rebuilt under their own name: their `model.joblib` holds random bytes.
- Disk use during a build is one extra version.

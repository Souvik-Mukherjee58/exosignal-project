# ADR 0012: Safe model promotion: checks before any write, a hash-chained history, rollback as a stack, compare-and-swap

Status: Accepted (2026-12-11)
Design doc: [docs/design/d2-safe-promotion.md](../design/d2-safe-promotion.md). Builds on ADR 0008 (registry
transactions), ADR 0009 (fail-closed artifact resolution) and ADR 0010 (verify pickles before loading).

## Context

Before D2 the registry let an operator take serving down without noticing: `register_version` accepted a missing
file, `promote` accepted a version whose files had changed since registration (the pointer switched, and the next
restart refused to start), a second rollback undid the first, the audit list lived in a git-ignored JSON file that
every promotion rewrote whole, and two operators acting on the same view of the active version both succeeded.
The design doc's Problem section records each symptom as measured on a copy of the committed artifact.

## Decision

1. Registration refuses a missing model or catalog file (F1). Promote and rollback run, under the ADR 0008 lock and
   before any write, the same checks serving runs at startup plus a re-hash of both files against the hashes
   recorded at registration (F2).
2. An append-only `promotion_history.jsonl` in the registry directory: one JSON record per line, each carrying the
   SHA-256 of the previous record (a hash chain), written with one `write` and an `fsync` (F3). Recovery truncates
   a torn last line and completes or aborts an interrupted promotion from the pointer actually on disk (F7).
3. Rollback replays the history as a stack of effective versions and goes to the entry below the top; it is refused
   when the stack has one entry (F4).
4. `promote` and `rollback` take the version the operator believes is active and refuse with a conflict, writing
   nothing, when it is not (compare-and-swap under the lock, F5).
5. Operators use `python -m app.registry_cli` (F6): it requires `--registry-dir`, refuses the repository's committed
   `backend/artifacts`, requires `--expected-active`, and exits 0 ok, 1 refused, 2 usage, 3 conflict, 4 broken
   history.
6. A broken history blocks promote and plain rollback; the incident path (`rollback --to V --broken-history-ack`)
   moves the broken file aside byte-identical and starts a new chain whose genesis records why (decision D2-Q2).
   Each history starts at genesis; the old list stays readable with `history --legacy` (decision D2-Q1).
7. `/metrics` reports `model_promotion_history_valid` (verified once at startup, read-only) and
   `model_active_version_info`.

## Alternatives considered

- **Keep the history in `registry.json` and add a chain**: every promotion would rewrite every past record, so one
  bad write could damage the whole record. Rejected.
- **SQLite (WAL) for the history**: a second transactional store whose state must agree with the pointer file, and
  a binary format operators cannot read with `cat`. Rejected; JSONL with one `fsync`ed append is enough for a
  human-driven, low-rate operation.
- **Git commits as the history**: new infrastructure and credentials inside the image. Rejected.
- **Leases with expiry instead of compare-and-swap**: clocks and renewals for an operation that happens a few times
  a month. Rejected.
- **Checks before taking the lock**: a file swapped between the check and the pointer switch would go unnoticed.
  Rejected; the checks run inside the lock.

## Consequences and limits

- A promotion still takes effect only when the app restarts (ADR 0009); the CLI says so.
- The chain detects accidental edits, truncation, reordering, torn writes and a history out of step with the
  pointer. It does not detect someone with write access rewriting the whole file from the first record; ADR 0013
  (an expected hash baked into the image, Proposed) would close that for the served model.
- On Windows a rename is not made durable by a directory `fsync`; after a power loss the previous pointer may come
  back, which recovery handles as an aborted promotion. Power loss is not tested; process kills are.
- No entry point changes the pointer without compare-and-swap (decision D2-Q3): `python -m app.pipeline registry
rollback` refuses (exit 2) and names the registry CLI; the build promotes only over the version active when it
  started.

## Rollback of this decision

The history file is additive: reverting the code leaves `promotion_history.jsonl` in place, unused, and
`registry.json` keeps working with the older code. A version already promoted stays active.

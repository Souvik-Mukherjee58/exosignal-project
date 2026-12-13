# D2: Safe model promotion

Status: Accepted design, not yet implemented (SDE3.md M1: design before code). Related: ADR 0008 (registry
transactions), ADR 0009 (fail-closed artifact resolution), ADR 0010 (verify pickles before loading), ADR 0013
(baked-in model hash, Proposed, not implemented).

## Problem

**Headline symptom: a corrupted version is promoted successfully, then refused by serving.** Reproduced 5 times out
of 5 on 2026-12-11 at affe742 (Windows 11, 16 logical CPUs, Python 3.11.15, idle machine), on a temporary copy of
the committed `v1_2026-10-29` directory, never on `backend/artifacts` itself:

```python
reg = ModelRegistry(artifacts_dir=tmp)                      # tmp holds three copies of v1_2026-10-29
reg.register_version("vb", f"{tmp}/vb/ltr_model.joblib", f"{tmp}/vb/planets.parquet", {}, {})
open(f"{tmp}/vb/ltr_model.joblib", "ab").write(b"\0")      # one byte appended after registration
reg.promote("vb")                                           # returns normally: vb is active
verify_required_pickles(resolve_active_artifact(Path(tmp))) # raises ArtifactIntegrityError
```

Result in all 5 runs: `promote` returned, the pointer named `vb`, and the serving checks raised
`ArtifactIntegrityError`. In production the API would refuse to start at its next restart (fail-closed, ADR
0009/0010): a "successful" promotion is an outage scheduled for the next deploy. The committed form of this
reproduction is the first failing test (`test_promote_refuses_a_file_whose_hash_changed`).

Promotion is otherwise transactional (ADR 0008): an intent in `registry.json`, the pointer switch in
`active_version.txt` as the commit point, a finalise step, and recovery from the pointer actually on disk, with 33
tests including real crash tests (`tests/registry_child.py` exits through `os._exit` between writes). The other
gaps, also measured 5/5 where they are behaviour:

2. `register_version` accepts a missing model or parquet file and records `sha256: null`.
3. The promotion history lives in `registry.json` (git-ignored) and is rewritten whole on every change: an edited,
   truncated or deleted history cannot be detected.
4. Rollback returns to `history[-1].from_version`: after promoting A then C, the first rollback returns A and the
   second returns C (it toggles instead of walking back), and the target's files are not verified.
5. Two operators promoting from the same view are serialised by the lock and both succeed: the second silently
   replaces the first (a lost update), and nobody is told.

## Requirements

Functional:

- F1 `register_version` refuses a missing model or parquet file and records both SHA-256 hashes.
- F2 `promote` and `rollback` refuse a target that serving would refuse: missing files, a missing or malformed
  hash (not 64 lowercase hex), files whose current SHA-256 differs from the hash recorded at register time, or a
  failure of the serving checks (`resolve_active_artifact` + `verify_required_pickles`) for that version.
- F3 An append-only, hash-chained history `promotion_history.jsonl` in the registry directory (below).
- F4 Rollback as defined by the model below; refused when the stack has one entry.
- F5 Compare-and-swap: `promote` and `rollback` take `expected_active`; a mismatch raises `RegistryConflict`
  naming the actual current version, and writes nothing.
- F6 CLI `registry promote|rollback|history|verify|init|compare`, exit codes: 0 ok; 1 refused by a check, a
  threshold or an empty rollback stack; 2 usage (including a refused registry directory); 3 CAS conflict; 4 history
  chain broken or out of sync with the pointer. `promote --require-compare-threshold X` refuses when
  Spearman(active, candidate) < X. PSI per feature joins `compare` in D6.
- F7 Recovery rolls forward or aborts every interrupted promotion or rollback, under the lock, idempotently, and
  is itself crash-safe.

Non-functional (measured numbers only):

- N1 Latency: today promote is 41.8-45.3 ms and rollback 42.6-46.3 ms (mean per run, 5 runs x 20). The added
  checks cost 1.57-2.00 ms (serving checks) + 2.68-3.01 ms (re-hashing planets.parquet), mean per run. Budget for
  M5: after-mean <= 46.3 ms (the highest baseline run mean) + 5.0 ms (the highest measured mean of the added
  checks) + the history append, which M5 measures and reports; no number is assumed for it here.
- N2 `verify` on a 10,000-line SYNTHETIC history: measured in M5, reported, no budget set before measuring.
- N3 No new dependency (stdlib hashlib, json, os; `filelock` is already locked).

## Non-goals

- An attacker with write access to the registry directory: they can rewrite the whole chain. The chain detects
  accidental and partial edits, truncation, reordering and torn writes; ADR 0013 is the stronger control and stays
  Proposed (threat model below).
- Multi-host registries: one registry directory per deployment, as today.
- Changing when a promotion takes effect: still at the next restart.
- The pipeline build (`app/pipeline_outputs.py`) keeps its register-then-promote step; it only gains F1/F2.

## Source of truth and the history format

- **The pointer `active_version.txt` is authoritative** for what is served: serving reads only it (ADR 0009). The
  history is the authoritative _record_ of how the pointer got there, and is checked against it: `verify` fails
  (exit 4) when the last record's version differs from the pointer.
- One JSON object per line, UTF-8, `\n`-terminated, keys sorted: `seq` (1, 2, ...), `action`
  (`genesis` | `promote` | `rollback`), `version`, `previous`, `model_sha256`, `parquet_sha256`, `at` (UTC ISO
  8601), `actor`, `reason`, `txn_id`, `prev_hash`, `hash`. `hash` = SHA-256 of the line's canonical JSON without
  `hash`; `prev_hash` = the previous line's `hash`, 64 zeros for seq 1.
- Append protocol: under the lock, `open(O_WRONLY|O_APPEND|O_CREAT)`, one `os.write` of the whole line, `fsync` of
  the file, and on POSIX an `fsync` of the directory when the file was created. A crash can leave at most a
  partial last line (no trailing `\n`).

## Write order and crash points

Promote (and rollback, which is a promote of the target computed by the model, with `action: rollback`):

| Step | Write                                                                                  | Crash right after it: state                     | Recovery                                                         |
| ---- | -------------------------------------------------------------------------------------- | ----------------------------------------------- | ---------------------------------------------------------------- |
| P0   | lock, recovery, checks (F2, F5): no writes                                             | nothing changed                                 | nothing                                                          |
| P1   | genesis record, only if the history is empty and a pointer exists                      | history = [genesis(pointer)], pointer unchanged | nothing: valid as is                                             |
| P2   | intent in `registry.json` (`pending`: txn_id, action, from, to, hashes, actor, reason) | pending; pointer = from                         | abort: clear pending, no history record                          |
| P3   | pointer switch (`os.replace`; the commit point)                                        | pending; pointer = to; no record                | roll forward: append the record (from the intent), then finalise |
| P3'  | crash inside the pointer write (temporary file left)                                   | pointer = from                                  | remove the orphan temporary file; abort                          |
| P4   | history append                                                                         | pending; pointer = to; record present           | finalise only (the append is keyed by txn_id)                    |
| P4'  | crash inside the append (partial last line)                                            | pointer = to; torn tail                         | truncate the torn tail, append the record, finalise              |
| P5   | finalise `registry.json` (statuses, clear pending)                                     | done                                            | nothing                                                          |

Recovery (every mutation runs it first, under the lock; also `registry recover`):
R1 remove orphan temporary files; R2 truncate a torn tail (bytes after the last `\n`; logged with their length;
a complete line that fails to parse or to verify is never touched: that is exit 4, not a repair); R3 resolve the
pending intent from the pointer actually on disk: pointer = to → append the record if its txn_id is absent, then
finalise; pointer = from → clear pending; neither → the pointer wins, clear pending, log ERROR (verify then
reports exit 4). Each step is idempotent, so a kill during recovery followed by recovery again gives the same
valid state; the crash tests kill recovery at R2, at the R3 append and at the R3 finalise.

## Rollback semantics (the model)

Replaying the history from seq 1 builds a stack of effective versions: `genesis v` → `[v]`; `promote v` → push v
(promoting the current top is a no-op: no record, as today); `rollback` → pop. The active version is the top.
Rollback targets the entry below the top and is refused (exit 1, nothing written) when the stack has one entry.

Example on an empty registry: promote A → [A]; promote B → [A, B]; rollback → [A] (active A); promote C →
[A, C]; rollback → [A]; rollback → refused, active stays A. With an existing pointer G (genesis): [G, A],
[G, A, B], [G, A], [G, A, C], [G, A], [G] (active G).

## Compare-and-swap

The CLI requires `--expected-active` for promote and rollback (the operator states the version they believe is
active). The check runs under the ADR 0008 file lock, after recovery: the lock gives mutual exclusion between
writers, and CAS catches the lost update, an operator acting on a stale view. On mismatch: `RegistryConflict:
expected <expected>, but the active version is <actual>`, exit 3, nothing written. The build passes the version that was active when it started (decision D2-Q3); `expected_active=None` remains only for library callers such as tests.

## Migration and where the registry lives

- Today's registries have no history file. The genesis record is bootstrapped from the current pointer and the
  hashes recorded in that version's `registry_entry.json`; it is written only by the first promote or rollback, or
  by an explicit `registry init`. The app never writes it, neither at startup nor on any read.
- The old `promotion_history` inside `registry.json` stays readable for `registry history --legacy` and is not
  migrated into the chain (open question below).
- Nothing in this work writes under the committed `backend/artifacts/**`. Tests use `tmp_path` only. The CLI
  requires `--registry-dir` and refuses (exit 2) when it resolves to the repository's committed
  `backend/artifacts`. Deploys keep the registry on a writable volume (for example `/data/artifacts`, seeded with
  the version directories), point the app at it with `ARTIFACTS_DIR=/data/artifacts`, and run the CLI with
  `--registry-dir /data/artifacts`; the promotion takes effect at the next restart. The current
  `docker-compose.yml` mounts the committed directory read-only, so it supports no promotion: DEPLOY.md says so.

## Platform durability

| Platform                 | Atomic switch                          | Durable when the call returns                                                                  | Gap                                                                                                         |
| ------------------------ | -------------------------------------- | ---------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------- |
| Linux (CI, Docker image) | `os.replace` (rename)                  | yes: file fsync, rename, directory fsync                                                       | none known                                                                                                  |
| Windows (development)    | `os.replace` (MoveFileEx, same volume) | the file contents, yes (fsync); the rename itself, not guaranteed: there is no directory fsync | after a power loss the previous pointer may come back; it is still a consistent state that recovery handles |

The code fsyncs the directory on POSIX (`registry_io._fsync_dir`, existing) and does nothing there on Windows,
by design. Crash tests (process kills) run on both; Linux CI is the reference. Power loss is not tested.

## Cost of the added checks and the lock

The checks run **inside** the lock, after recovery and before the intent (P0), and compare against the hashes
recorded at register time, re-hashing the files under the lock. Holding the lock for them costs, measured:
1.57-2.00 ms (serving checks) + 2.68-3.01 ms (planets.parquet re-hash) per run mean, on top of today's
41.8-46.3 ms hold for the whole promote; the lock's timeout is 30 s (`DEFAULT_LOCK_TIMEOUT`). Running them before
the lock was rejected: a file swapped between the check and the pointer write would go unnoticed. Inside the lock,
registry writers are excluded; a process that bypasses the registry could still change a file after the check,
which is detected by serving's own verification at load (ADR 0009/0010, fail-closed) and by `verify`, which
re-hashes the active version's files against its record.

## Options considered

History store: (a) keep it in registry.json with a chain: every promotion rewrites all past lines, rejected;
(b) append-only JSONL with a hash chain: chosen; (c) SQLite (WAL): a second transactional store to keep consistent
with the pointer, rejected; (d) git commits: new infrastructure and credentials in the image, rejected.
Concurrent promoters: (a) serialise only (today): lost updates, rejected; (b) CAS under the lock: chosen; (c)
leases with expiry: clocks and renewals for a rare, human-driven operation, rejected.
Where the checks run: before the lock (rejected, see above) or inside it (chosen).

## Failure modes

| Failure                                            | Detection                       | Effect on users | Mitigation                      | Test                                                       |
| -------------------------------------------------- | ------------------------------- | --------------- | ------------------------------- | ---------------------------------------------------------- |
| Corrupted file after register                      | re-hash at P0                   | none            | refused, exit 1                 | test_promote_refuses_a_file_whose_hash_changed             |
| Model or parquet missing at register               | F1                              | none            | refused                         | test_register_refuses_a_missing_model_file                 |
| Malformed or missing hash                          | F2                              | none            | refused                         | test_promote_refuses_a_malformed_hash                      |
| Crash at P1 (after genesis)                        | none needed                     | none            | valid as is                     | test_crash_after_genesis_leaves_a_valid_history            |
| Crash at P2 (after the intent)                     | recovery R3                     | none            | abort                           | test_crash_after_intent_is_aborted                         |
| Crash at P3' (inside the pointer write)            | recovery R1, R3                 | none            | orphan removed, abort           | test_crash_inside_pointer_write_is_aborted                 |
| Crash at P3 (after the pointer)                    | recovery R3                     | none: live      | record appended, finalised      | test_crash_after_commit_appends_the_record_once            |
| Crash at P4' (inside the append)                   | recovery R2, R3                 | none: live      | tail truncated, record appended | test_a_torn_last_line_is_repaired_by_recovery              |
| Crash at P4 (after the append)                     | recovery R3                     | none: live      | finalise only                   | test_crash_after_append_finalises_without_a_second_record  |
| Crash during recovery (R2, R3 append, R3 finalise) | recovery again                  | none            | idempotent steps                | test_recovery_survives_a_crash_inside_itself               |
| History line edited or reordered                   | verify (chain)                  | none            | exit 4, runbook                 | test_verify_reports_the_first_broken_line                  |
| History deleted or out of sync                     | verify (last record vs pointer) | none            | exit 4, runbook                 | test_verify_flags_a_history_out_of_sync_with_the_pointer   |
| Two operators, same stale view                     | CAS under the lock              | none            | loser exit 3, names actual      | test_two_processes_one_winner (x20)                        |
| Rollback target corrupted                          | F2 on the target                | none            | refused, active unchanged       | test_rollback_refuses_a_target_that_fails_its_hashes       |
| Rollback with a one-entry stack                    | model                           | none            | refused, exit 1                 | test_rollback_with_one_entry_is_refused_and_writes_nothing |
| CLI aimed at the committed artifacts               | path check                      | none            | exit 2                          | test_cli_refuses_the_committed_artifacts_directory         |
| Disk full during the append                        | OSError at P4                   | none: live      | logged; recovery appends later  | test_a_failed_append_is_completed_by_recovery              |

Added while building D2 (each test failed first):

| Failure                                                                                       | Detection                     | Effect on users                     | Mitigation                                                                            | Test                                                                                                                                                              |
| --------------------------------------------------------------------------------------------- | ----------------------------- | ----------------------------------- | ------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Crash inside the first append, after the file was created                                     | the model test found it       | none                                | genesis is written when the history has no records, not only when the file is missing | test_an_empty_history_file_left_by_a_crash_still_gets_its_genesis                                                                                                 |
| Rollback when the history's top differs from the pointer                                      | stack top vs pointer          | none                                | refused (exit 4), nothing written                                                     | test_rollback_refuses_when_the_history_is_out_of_sync_with_the_pointer                                                                                            |
| Broken chain during an incident                                                               | verify exit 4                 | none: serving continues             | incident path `rollback --to --broken-history-ack`                                    | test_an_incident_rollback_starts_a_valid_new_chain_and_keeps_the_broken_file                                                                                      |
| Promote or plain rollback on a broken chain                                                   | check_chain                   | none                                | refused, exit 4                                                                       | test_plain_rollback_and_promote_refuse_a_broken_chain                                                                                                             |
| Incident path on a healthy chain, without a reason, at a failing target, or with a stale view | checks under the lock         | none                                | refused (1, 1, 1, 3), nothing moved                                                   | test_the_ack_on_a_history_that_verifies_is_refused, test_the_ack_needs_a_reason, test_the_target_must_pass_its_checks, test_a_stale_expected_active_is_a_conflict |
| Crash inside the incident rollback (before the pointer, the move, the genesis, the finalise)  | recovery                      | none                                | abort (pointer unchanged) or complete; the broken file byte-identical                 | test_a_crash_inside_the_incident_rollback_is_recovered (4 cases)                                                                                                  |
| Crash inside the recovery of an incident                                                      | recovery again                | none                                | idempotent steps                                                                      | test_a_crash_inside_the_recovery_of_an_incident_is_recovered                                                                                                      |
| Broken chain at startup                                                                       | read-only verify at startup   | none: the checked pointer is served | `model_promotion_history_valid` 0, ERROR log, runbook                                 | test_a_broken_history_at_startup_reports_0_logs_an_error_and_still_serves                                                                                         |
| Operators unsure which version is served                                                      | /metrics                      | none                                | `model_active_version_info`                                                           | test_a_valid_history_reports_1_and_the_served_version                                                                                                             |
| Promote and rollback racing between processes                                                 | CAS under the lock            | none                                | one winner, loser exit 3                                                              | test_promote_and_rollback_interleaved_keep_the_chain_valid (x20)                                                                                                  |
| A candidate whose ranking moved too far                                                       | `--require-compare-threshold` | none                                | refused, exit 1                                                                       | test_promote_with_a_compare_threshold_refuses_a_ranking_that_moved_too_far                                                                                        |

Covered: 17 of the 17 rows in the first table and 11 of 11 added rows, each by the test named.

## Observability

Logs: recovery actions at WARNING (`Recovery: ...`); a broken chain at startup and every incident rollback at
ERROR. CLI exit codes (F6) for scripts. Serving process `/metrics` (JSON, `subsystems.model_registry`):
`model_promotion_history_valid` (1 if the history verified at startup, read-only, else 0) and
`model_active_version_info` (`{"version": <served>}`). Alert: `model_promotion_history_valid` = 0 →
[runbook](../runbooks/model-promotion.md), "History is broken".

## Rollout and rollback of this change

The history file is additive: older code ignores it. The first promote or rollback (or `registry init`) writes the
genesis record. `promote(version)` without `expected_active` keeps working. Reverting the code leaves the history
file in place, unused.

## Test plan

- Unit, each failing first: every row of the failure-mode table.
- Model test: a hypothesis `RuleBasedStateMachine` with a plain-Python reference model (the stack above) against
  the real registry in `tmp_path`, over random register, promote, rollback, corrupt-a-file, crash-at-step and
  recover rules (in-process crashes raise a `BaseException` subclass at the write seams, which no `except
Exception` catches). After every step: the pointer equals the model's top, `verify` passes, and the active
  version passes its hashes. Settings pinned like the existing property tests (derandomize, max_examples,
  deadline=None, database=None).
- Crash tests with real process kills (`registry_child.py`, `os._exit`) at P1, P2, P3', P3, P4', P4 and inside
  recovery.
- Concurrency: two processes with the same `expected_active`, exactly one winner and one exit-3 loser whose
  message names the winner, 20 repeats; promote and rollback interleaved, 20 repeats, the chain valid after each.
- CLI: exit codes 0-4 and the registry-directory refusal.

## Threat model (history chain vs ADR 0013)

Detected: accidental edits, truncation, deleted or reordered lines, torn writes, a history that disagrees with the
pointer, a served file that changed after its record. Not detected: a deliberate rewrite of the whole history file
from seq 1 by someone with write access. ADR 0013 (the expected hash baked into the image) would close that for
the served model; until it is approved, the chain is the interim control.

## Decisions (DECISIONS.md)

- Q1 APPROVED: each history starts at genesis; the old list in registry.json stays readable through
  `registry_cli history --legacy` (not migrated into the chain).
- Q2 APPROVED: on a broken chain (exit 4) promote and plain rollback refuse. The incident path
  `rollback --to <version> --expected-active <v> --broken-history-ack "<reason>"` runs every F2 check on the
  explicit target and the CAS under the lock, then: intent, pointer switch (commit point), the broken file moved
  aside as `promotion_history.broken-<UTC>.jsonl` (never deleted), a new chain whose genesis carries the reason and
  the broken file's SHA-256, finalise; logged at ERROR. Recovery aborts it while the pointer still names the old
  version and completes it once the pointer names the target (app/ml/registry_incident.py).
- Q3 APPROVED: no entry point changes the pointer without compare-and-swap. `python -m app.pipeline registry
rollback` refuses with exit 2 and `use: python -m app.registry_cli rollback --expected-active <version>
--registry-dir <dir>` (tests/test_pipeline_cli.py). The build's own promotion (`python -m app.pipeline build`)
  expects the version that was active when the build started; if another version was promoted meanwhile, the new
  version is registered but not promoted, through the build's existing non-fatal registry step
  (tests/test_pipeline_promotion_cas.py). `scripts/check_registry_in_image.py` (a CI check inside the image, on a
  temporary copy) is unchanged.
- Build conflict (APPROVED 2026-12-14): when the active version changed during a build, the build's version stays
  registered and is not promoted (non-fatal, ADR 0008); the pipeline logs a WARNING naming the build's version, the
  version it expected and the one now active, prints the same line, and names the `registry_cli promote` command
  (test_a_build_conflict_is_a_warning_naming_both_versions).

## Measured after (SDE3.md M5)

Same script and machine as the baseline (a temporary copy of the committed version, Windows 11, 16 CPUs, Python
3.11.15; idle: no test process running, 3.0-7.5 % CPU and 16.7-16.8 GB free RAM before each run), 5 runs x N=20,
2026-12-11, code at c628a83. Range of the 5 run means (p95 range in brackets):

| Operation                                                     | Before (M2)              | After (M5)                   |
| ------------------------------------------------------------- | ------------------------ | ---------------------------- |
| promote                                                       | 41.8-45.3 ms [47.9-54.9] | 44.8-46.2 ms [48.3-51.8]     |
| rollback                                                      | 42.6-46.3 ms [49.6-54.6] | 47.7-52.7 ms [52.0-61.9]     |
| history append alone                                          | -                        | 3.8-10.7 ms [10.5-14.5]      |
| verify chain, 10,000-line SYNTHETIC history (N2; N=5 per run) | -                        | 125.2-141.8 ms [128.7-153.2] |

Budget (N1): the highest baseline mean 46.3 ms + 5.0 ms for the added checks + the history append (lowest run mean
3.8 ms) = 55.1 ms. Highest after-mean: promote 46.2 ms, rollback 52.7 ms: within budget. The baseline's symptoms
on the same copy: a missing file is now refused at register (RegistrationRefused), a corrupted version at promote
(PromotionRefused), and two rollbacks after promoting A then C walk back (A, then the version before it) instead of
returning to C.

## Pre-mortem (SDE3.md M8; written before closing D2)

"This fails in production because ..." Each cause has a test or a stated limit.

| Cause                                                                                     | Test or limit                                                                                                                                                                                                                           |
| ----------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Someone runs a promotion against the image's read-only files or the compose mount (`:ro`) | Limit: DEPLOY.md requires a writable registry volume; the CLI refuses the committed directory (test_cli_refuses_the_committed_artifacts_directory); another unwritable directory stops the command with the OS error (not tested in D2) |
| The operator promotes and forgets to restart                                              | Limit: by design (ADR 0009); the CLI says "takes effect when the app restarts", `/metrics` `model_active_version_info` and `/api/v1/models/registry/active` `serving_matches_pointer` show the gap; runbook step 3                      |
| Two operators act on the same stale view                                                  | test_two_processes_one_winner (x20), test_promote_and_rollback_interleaved_keep_the_chain_valid (x20)                                                                                                                                   |
| Someone "fixes" the history by hand                                                       | verify exit 4 (test_verify_reports_the_first_broken_line), startup metric 0 (test_a_broken_history_at_startup_reports_0_logs_an_error_and_still_serves), incident path (test_promotion_incident.py)                                     |
| A crash or a full disk in the middle of a promotion or an incident rollback               | test_promotion_crashes.py (real kills at every write), test_a_failed_append_is_completed_by_recovery, the incident crash tests, the model test's crash rule                                                                             |
| Several machines, each with its own registry volume, drift apart                          | Limit: one registry per deployment; the lock is a local file lock and is not safe across hosts or on a network file system. Multi-machine promotion is P2                                                                               |
| An operator uses the old `pipeline registry rollback` from habit, without CAS             | test_registry_rollback_refuses_and_changes_nothing, test_registry_rollback_without_history_refuses_and_names_the_safe_command (exit 2)                                                                                                  |
| The history grows until startup or verify is slow                                         | Measured: 125-142 ms for 10,000 records (M5); one record per promotion                                                                                                                                                                  |
| Power loss on Windows brings back the previous pointer                                    | Limit: no directory fsync on Windows (Platform durability); recovery treats it as an aborted promotion; power loss is not tested                                                                                                        |
| Someone with write access rewrites the whole history consistently                         | Limit: not detected (Threat model); ADR 0013 (Proposed)                                                                                                                                                                                 |
| The compare threshold is set without data behind it                                       | Limit: no default threshold is shipped; D6 measures the noise floor before one is proposed                                                                                                                                              |

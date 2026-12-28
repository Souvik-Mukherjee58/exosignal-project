# Runbook: model promotion and rollback

Design: [docs/design/d2-safe-promotion.md](../design/d2-safe-promotion.md). Decision: [ADR 0012](../adr/0012-safe-model-promotion.md).

Every command runs from `backend/` against the registry on the writable volume (`/data/artifacts` below), never
against the repository's committed `backend/artifacts` (the CLI refuses it, exit 2). A promotion or rollback
changes `active_version.txt` only; **the app serves the new version after it restarts**.

| exit | meaning                                                                         |
| ---- | ------------------------------------------------------------------------------- |
| 0    | done                                                                            |
| 1    | refused: a check failed, the compare threshold, or nothing to roll back to      |
| 2    | usage: a missing or wrong option, or a refused registry directory               |
| 3    | conflict: the active version is not the one you named in `--expected-active`    |
| 4    | the history is broken or out of step with the pointer (see "History is broken") |

The outputs below are real, from a run on 2026-12-11 against a temporary copy of the committed version (two
copies named `v_good` and `v_bad`, so their rankings are identical); long hashes are cut with `…`.

## A bad model was promoted: roll back with one command

Symptom: rankings look wrong after a release; `/metrics` shows `model_active_version_info: {"version": "v_bad"}`.

1. Check what is active and what is below it:

   ```
   $ python -m app.registry_cli history --registry-dir /data/artifacts
   {"action": "genesis", ..., "seq": 1, ..., "version": "v_good"}
   {"action": "promote", ..., "reason": "release 42", "seq": 2, ..., "version": "v_bad"}
   ```

2. Roll back, naming the version you believe is active:

   ```
   $ python -m app.registry_cli rollback --expected-active v_bad --reason "INC-7 bad rankings" --actor oncall --registry-dir /data/artifacts
   rolled back to v_good (was v_bad); it takes effect when the app restarts
   (exit 0)
   ```

3. Restart the app (`fly machine restart <id>` for each machine, or `docker compose restart backend`), then check
   `/metrics` → `subsystems.model_registry.model_active_version_info` and
   `GET /api/v1/models/registry/active` → `served_version` both name `v_good`.

4. Confirm the record: `verify` prints `ok` (exit 0); `history` ends with
   `{"action": "rollback", ..., "previous": "v_bad", "reason": "ROLLBACK: INC-7 bad rankings", "seq": 3, ..., "version": "v_good"}`.

Rollback goes to the version below the top of the history's stack: a second rollback goes further back, never
"forward" again. With nothing below, it refuses and writes nothing:

```
$ python -m app.registry_cli rollback --expected-active v_good --registry-dir /data/artifacts
refused: the history has one entry, so there is nothing to roll back to
(exit 1)
```

To go to a specific version instead, promote it (`promote <version> --expected-active <active>`).

## Exit 3: conflict

```
$ python -m app.registry_cli promote v_good --expected-active v_good --registry-dir /data/artifacts
conflict: expected v_good, but the active version is v_bad
(exit 3)
```

Someone else changed the active version since you looked. Nothing was written. Read `history`, agree with whoever
made the change, and retry with the version that is really active.

## Exit 1 on promote: the version fails its checks

The CLI refuses a version that serving would refuse (missing files, a missing or malformed hash, bytes that differ
from the hashes recorded at registration). Nothing was written; the active version is unchanged. Rebuild and
register the version with the pipeline; never edit a recorded hash. To refuse a candidate whose ranking moved too
far from the active one, add `--require-compare-threshold <Spearman>`; `compare A B` prints the Spearman
correlation of `priority_rank`, the top-10/25/50 overlap and the largest rank moves.

## History is broken (exit 4, or `model_promotion_history_valid` = 0)

Symptom: `/metrics` → `subsystems.model_registry.model_promotion_history_valid: 0`, an ERROR line
`The promotion history does not verify: ...` at startup, or:

```
$ python -m app.registry_cli verify --registry-dir /data/artifacts
broken: record 2 does not match its hash chain
(exit 4)
```

The app keeps serving the version the pointer names (it is checked at startup either way). Promote and plain
rollback refuse with exit 4 until this is resolved:

```
$ python -m app.registry_cli rollback --expected-active v_good --registry-dir /data/artifacts
broken: the promotion history does not verify: record 2 does not match its hash chain
(exit 4)
```

1. Copy `promotion_history.jsonl` somewhere safe and find out who or what changed it (the first broken record is
   named). If a crash left a half-written last line, any registry command repairs it: run `init`, then `verify`.
2. If you need to change the active version now, use the incident path. It checks the target like a promotion,
   moves the broken file aside (never deleted), and starts a new chain whose first record carries your reason and
   the broken file's SHA-256:

   ```
   $ python -m app.registry_cli rollback --to v_good --expected-active v_good --broken-history-ack "INC-8 history edited by hand" --actor oncall --registry-dir /data/artifacts
   Incident rollback v_good -> v_good past a broken history (record 2 does not match its hash chain); moved to promotion_history.broken-20261211T094551853290Z.jsonl (sha256 3e4b14a65ef9…); reason: INC-8 history edited by hand
   incident rollback to v_good (was v_good); a new history chain starts
   (exit 0)

   $ python -m app.registry_cli verify --registry-dir /data/artifacts
   ok
   (exit 0)
   ```

   `history` then shows one genesis record with `broken_history_file`, `broken_history_sha256` and your reason.
   The new chain has one entry, so a plain rollback refuses until the next promotion.

3. Restart the app and check `model_promotion_history_valid` is 1.

## A promotion was interrupted (crash, killed process, full disk)

Every registry command first completes or aborts an interrupted promotion from the pointer actually on disk
(logged at WARNING as `Recovery: ...`). Run `init` (it recovers, and writes a first record only if the history is
empty), then `verify`. If `verify` still exits 4, follow "History is broken".

## A pipeline build was killed or refused

A killed build never changes a published version (`docs/design/d5-pipeline-crash-safety.md`).

| What you see                                          | What to do                                                                  |
| ----------------------------------------------------- | --------------------------------------------------------------------------- |
| The build was killed                                  | run the same command again; it removes the leftovers in `artifacts/.build/` |
| `VersionExists ... already exists with other content` | the input or code changed: build with another `--version`                   |
| `BuildInProgress`                                     | another build is running in the same artifacts directory: wait for it       |

## Rolling back this tooling

The history file is additive: older code ignores it and the active version stays active. Revert the commits and
redeploy; leave `promotion_history.jsonl` in place.

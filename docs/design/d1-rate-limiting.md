# D1: Rate limiting across workers

Status: implemented; SQLite is the default since 2026-12-28. Owner: backend. Decision:
[ADR 0015](../adr/0015-shared-rate-limit-store.md). Operators: [runbook](../runbooks/rate-limiting.md).

## Problem

`RateLimitingMiddleware` (backend/app/observability.py) keeps a sliding log of request times per client IP in a
Python dict, one per process. The image starts `uvicorn --workers ${WORKERS:-2}` (backend/Dockerfile), so each
worker counts only the requests the kernel happened to hand it. The code says so itself: "N workers or instances
allow N x limit". Measured before the change: 2 workers let 240 requests through for a limit of 120 (see
"Measured").

## Requirements

Functional:

- R1 Within one machine, the number of requests allowed per client in any 60 s window is at most
  `RATE_LIMIT_PER_MINUTE`, whatever the number of worker processes.
- R2 Client-visible behaviour is unchanged: the same 429 envelope and headers (`Retry-After`, `X-RateLimit-*`,
  `X-Request-ID`), the same exempt paths, the same `TRUSTED_PROXY_HOPS` handling of `X-Forwarded-For`.
- R3 A store failure never turns into a 5xx for the client (see the failure-mode table for what it does instead).
- R4 The store stays bounded under many distinct clients (100,000 keys tested; its size measured).

Non-functional (the numbers are in "Measured"):

- N1 The allowance with 2 workers is the limit, not 2x the limit.
- N2 The per-request cost of the shared check is measured on the final code, and the budget is set from it in the ADR.
- N3 No new dependency: `sqlite3` is in the standard library.

## Non-goals

- A limit across machines or regions (several Fly machines): each machine has its own store. P2 measures the
  options for that; new infrastructure is NEEDS-USER.
- Per-route or per-API-key limits, quotas, billing.
- Protection against a distributed attack: that belongs at the edge.

## Options

| Option                                                   | Cost per request                           | Complexity                                              | On failure                                                              | Operational burden                                                                                                                                                           |
| -------------------------------------------------------- | ------------------------------------------ | ------------------------------------------------------- | ----------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| (a) Divide the limit by the number of workers            | none                                       | trivial                                                 | nothing to fail                                                         | none, but wrong: the kernel does not spread one client's connections evenly, so a client gets anywhere between limit/N and limit, and keep-alive pins a client to one worker |
| (b) Shared SQLite file (WAL) on the machine's local disk | one short write transaction (see Measured) | moderate: one table, one transaction per check, a sweep | the store can be locked, corrupt, read-only or full: each handled below | a file per machine; nothing to run                                                                                                                                           |
| (c) Edge limit (Fly proxy, a CDN)                        | none in the app                            | configuration outside the repo                          | the edge's behaviour                                                    | new infrastructure or a paid feature: NEEDS-USER                                                                                                                             |
| (d) Redis                                                | a network round trip                       | a new service, client library and credentials           | Redis down: same choice as (b)                                          | a service to run and secure; rejected unless (b) fails its budget                                                                                                            |

## Decision

(b) for production behind a `RateLimitStore` interface, with `InMemoryStore` (today's behaviour, for development
and one worker) and `SQLiteStore`. The store is chosen by a setting, and `sqlite` is the default: a deployment that
sets nothing gets the limit it configured.

Window algorithm: keep today's sliding log, so R2 holds exactly: a request is allowed if fewer than `limit` of the
client's recorded requests are newer than `now - 60 s`, and only allowed requests are recorded. Alternatives:
a fixed window (one counter per key, cheapest, but up to 2x the limit across a window boundary: fails R1); a
sliding-window counter (two counters weighted; approximate, can exceed the limit slightly: fails R1); GCRA or a
token bucket (one row per key, exact rate, but with a burst of `limit` it allows close to 2x the limit in some
60 s windows: fails R1 as stated). The sliding log stores at most `limit` rows per key; the boundaries are tested
with an injected clock (exactly at `now - 60 s` the old request no longer counts).

Clock: `time.monotonic()` is per process and cannot be shared, so the shared store uses wall-clock time
(`time.time()`); a clock step backwards can only make the limit stricter for at most the step, forwards looser
for the step. Stated as a limit; tested with an injected clock.

## Concurrency and crash consistency

- One check = one SQLite transaction (`BEGIN IMMEDIATE`): delete the key's rows older than the window, count
  the rest, insert one row if the count is below the limit, commit. `BEGIN IMMEDIATE` takes the write lock first,
  so two processes cannot both read "limit - 1" and both insert: the check-then-insert is atomic across
  processes. WAL mode lets readers proceed during the write.
- Idempotency: none is needed; each request is one check. A client's retry is a new request and is counted.
- Crash at any point: inside the transaction, SQLite rolls it back (journal); after commit, the row is durable
  enough for its purpose. With `synchronous=NORMAL` in WAL mode a power loss can lose the last commits: the
  store then under-counts by those requests for at most 60 s. Limiter state is ephemeral; losing it is allowed,
  corrupting the app is not.
- Recovery: on open, `PRAGMA quick_check`; a file that fails it, or that is not a database, is renamed aside and
  recreated (logged, counted). Renaming is atomic; a crash during it leaves either the old or the new file.
- Bounded size: a key's rows are deleted when it is checked; a sweep (every K checks, K a parameter) deletes rows
  older than the window for all keys. Upper bound: (distinct keys in 60 s) x limit rows; measured with 100,000
  keys at M5.

## Platform guarantees

|                       | Linux (CI, image)                                                                       | Windows (development)               |
| --------------------- | --------------------------------------------------------------------------------------- | ----------------------------------- |
| Cross-process locking | POSIX advisory locks on a local file system; not on NFS                                 | `LockFileEx`; not on network shares |
| WAL                   | supported                                                                               | supported                           |
| Where the file lives  | the container's local disk (`/tmp` or a volume), shared by the workers of one container | a temporary directory               |

## Failure modes

| Failure                                      | Detection                               | User impact                                                       | Mitigation                                                                                                                     | Test (written first)                                                      |
| -------------------------------------------- | --------------------------------------- | ----------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------ | ------------------------------------------------------------------------- |
| Database locked longer than the busy timeout | `sqlite3.OperationalError`              | none: the request is checked by the process-local limiter instead | degrade to `InMemoryStore` for that check; counter `rate_limit_store_errors_total{reason="locked"}`; WARNING log, rate-limited | test_a_locked_store_falls_back_to_the_local_limit                         |
| Corrupt or non-database file                 | `quick_check` / `DatabaseError` at open | none                                                              | rename aside, recreate, log ERROR, count                                                                                       | test_a_corrupt_store_is_recreated                                         |
| Read-only directory or file                  | `OperationalError` at open or write     | none                                                              | degrade to local, count `reason="readonly"`                                                                                    | test_a_read_only_store_falls_back                                         |
| Disk full                                    | `OperationalError` (`SQLITE_FULL`)      | none                                                              | degrade to local, count `reason="full"`                                                                                        | test_a_full_disk_falls_back (injected)                                    |
| 100,000 distinct clients                     | row count / file size                   | none                                                              | per-key delete + sweep                                                                                                         | test_the_store_stays_bounded_with_100k_keys                               |
| Spoofed `X-Forwarded-For`                    | trusted-hop logic (unchanged)           | none                                                              | the same hop rule as today                                                                                                     | the existing middleware tests, run against both stores                    |
| Clock step                                   | injected clock                          | stricter or looser by the step, at most 60 s                      | stated limit                                                                                                                   | test_a_clock_step_backwards_never_allows_more_than_the_limit              |
| Two processes race on the last slot          | `BEGIN IMMEDIATE`                       | none                                                              | atomic check-and-insert                                                                                                        | test_four_processes_never_exceed_the_limit (4 x 200 requests, 20 repeats) |

Added after review (2026-12-14): the check blocks. `SQLiteStore.hit` waits up to the busy timeout for the
write lock (0.25 s; the longest single check measured at M2 was 133 ms with 4 processes), and the middleware runs on
the worker's event loop, so a blocked check would stall every request on that worker, including probes.

| Failure                                            | Detection                                                                                        | User impact                                                         | Mitigation                                                                                                                                                                     | Test (written first)                                                                                                     |
| -------------------------------------------------- | ------------------------------------------------------------------------------------------------ | ------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------ |
| A check waits for the write lock on the event loop | latency of an exempt request (`/health`) on the same worker while another process holds the lock | every request on the worker waits, up to the busy timeout per check | `hit()` runs in a worker thread (`anyio.to_thread.run_sync` with a dedicated `CapacityLimiter`), so the loop keeps serving; the limited requests wait for their own check only | test_a_blocked_check_does_not_stall_other_requests (p95 of `/health` during contention, threshold from the measured run) |

Added when SQLite became the default (2026-12-28). Each row was a defect in the first version of the store; its test
failed before the fix:

| Failure                                                        | What happened                                                                                                                                                                          | Mitigation                                                                                                                   | Test                                                                                                                                            |
| -------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------- |
| Several workers find the same corrupt file                     | each moved the file aside, so a worker could move the new good file away and count alone; on Windows the move raised an error that was not a `StoreUnavailable` (a 500 for the client) | opening holds a file lock (`<path>.lock`); the bad file is moved once; every `OSError` while opening is a `StoreUnavailable` | test_processes_that_find_a_corrupt_file_together_still_share_one_limit (x20), test_a_corrupt_file_that_cannot_be_moved_raises_store_unavailable |
| The file becomes corrupt while the app runs                    | every check fell back until the app restarted                                                                                                                                          | the connection is dropped, and the next check reopens and recreates the file                                                 | test_a_file_that_becomes_corrupt_is_recreated_on_the_next_check                                                                                 |
| The file is deleted or replaced under a running worker (Linux) | that worker kept counting in the deleted file, apart from the others                                                                                                                   | each check compares the file's device and inode with the ones it opened                                                      | test_a_worker_whose_file_was_deleted_joins_the_new_one                                                                                          |

Why degrade to the local limiter rather than fail open or closed: failing closed turns a disk problem into an
outage of a read-only catalog API; failing open removes all protection. Degrading keeps today's per-process limit
(at most N x limit), which is the system's behaviour before D1, and is visible in a counter and an alert.

## Observability

Counters per process, reported at `/metrics` under `subsystems.rate_limit`: `allowed_total`, `rejected_total`,
`store_errors_total` by reason, `fallback_checks_total`, and check-duration buckets (bounds chosen from the M2
distribution, documented with the test). Per-process counters are a stated limit of the JSON `/metrics` (the
worker that answers reports its own); D3 decides whether metrics move to a shared form. Alert: any
`store_errors_total` increase. Runbook: docs/runbooks/rate-limiting.md.

## Rollout and rollback

A setting selects the store (`RATE_LIMIT_STORE=sqlite|memory`, `RATE_LIMIT_STORE_PATH`). It shipped with `memory` as
the default (2026-12-14) and switched to `sqlite` after the measurement below. Rollback: set `memory` and restart; the SQLite
file can be deleted at any time (state is ephemeral).

## Test plan

Failure-mode tests above, then behaviour tests (both stores pass the same contract suite: limit, window boundary,
exempt paths, headers), property tests (hypothesis: for any request-time sequence the number allowed in every
60 s window is at most the limit; the SQLite store agrees with a plain-Python reference model), concurrency (real
processes: 4 x 200 requests against one store, total allowed at most the limit, 20 repeats), crash tests (a process
killed inside a check leaves a store that opens and still enforces the limit), and the multi-worker measurement
with real `uvicorn --workers 2` at M2 and M5.

## Open questions (→ DECISIONS.md)

- Q1 DECIDED (2026-12-14): the setting `RATE_LIMIT_STORE_PATH`; by default
  `<system temp directory>/exosignal-ratelimit-<port>.sqlite3`, where the port is the one the request arrived on
  (`scope["server"]`), so two app instances on one host never share a limit by accident. Each worker opens the
  store on its first rate-limited request. Tests for the default and the override.
- Q2 DECIDED (2026-12-14): deferred to D3. In D1 the counters at `/metrics` are per worker (the worker that
  answers reports its own), and the docs say so.

## Measured

`python scripts/measure_rate_limit.py --repeats 20 --out rate-limit.json`, 2026-12-28, AMD Ryzen 7 8840HS (8 cores, 16 threads),
32 GB RAM, Windows 11, Python 3.11.15, real uvicorn workers with one pinned keep-alive connection per worker.
Allowance: 20 repeats of 240 requests per worker by one client, limit 120. Latency: `GET /`, client side, 20 repeats of
1,000 requests; the range is over the repeats.

| Store  | Workers | Allowed         | p50 (ms)  | p95 (ms)  |
| ------ | ------- | --------------- | --------- | --------- |
| memory | 1       | 120 in 20 of 20 | 0.66-0.91 | 0.91-1.84 |
| sqlite | 1       | 120 in 20 of 20 | 1.05-1.90 | 1.83-3.85 |
| memory | 2       | 240 in 20 of 20 | 0.66-0.96 | 1.10-1.82 |
| sqlite | 2       | 120 in 20 of 20 | 1.07-1.79 | 1.68-3.00 |

Every other multi-process test of the limiter was also run 20 times on that day, and every run passed (440 of 440 tests).

The shared check costs about 0.5 ms at p50 and 0.7 ms at p95 here in the median repeat, and 1.0 ms and 2.3 ms in the worst. Part of it is the hop to a worker thread
that keeps the event loop free. Not measured: Linux, and Fly's shared CPU.

Why pinned connections: which worker accepts a new connection is up to the kernel. On this machine one worker took
all 40 of 40 sequential connections in one of six servers, so a burst of new connections can pass a "shared limit" test
with a single worker doing all the counting.

Tolerance: none while the store answers. Each check that falls back (`fallback_checks` at `/metrics`) counts in its
worker only, so a full outage of the store allows at most workers x limit, on top of what
the store had already allowed in that window.

## Pre-mortem (written before closing D1)

"This fails in production because ..."

| Cause                                                                                                                                       | Test or limit                                                                                                                                    |
| ------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------ |
| The temp directory is read-only or full, so every check falls back and the limit is per worker again                                        | no 5xx (test_a_store_that_cannot_open_falls_back_and_is_retried); `store_errors` at `/metrics` and one WARNING a minute; runbook                 |
| Another process holds the write lock for a long time: checks queue on the worker's single check thread, each waiting up to the busy timeout | the event loop stays free (test_a_blocked_check_does_not_stall_other_requests); limit: rate-limited requests are slow until the lock is released |
| The deployment grows to two machines and the limit doubles                                                                                  | limit: one store per machine; a store shared between machines is a separate design                                                               |
| `TRUSTED_PROXY_HOPS` is wrong, so every client shares the proxy's address and gets 429                                                      | limit: unchanged by D1; DEPLOY.md sets it for Fly; the runbook's "everyone gets 429" entry                                                       |

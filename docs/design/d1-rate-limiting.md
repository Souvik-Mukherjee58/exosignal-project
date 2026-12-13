# D1: Rate limiting across workers

Status: design, before any code (SDE3.md M1). Owner: backend. Linked ADR: written at M7.

## Problem

`RateLimitingMiddleware` (backend/app/observability.py) keeps a sliding log of request times per client IP in a
Python dict, one per process. The image starts `uvicorn --workers ${WORKERS:-2}` (backend/Dockerfile), so each
worker counts only the requests the kernel happened to hand it. The code says so itself: "N workers or instances
allow N x limit". The real allowance has not been measured: M2 measures it (below) before anything changes.

## Requirements

Functional:

- R1 Within one machine, the number of requests allowed per client in any 60 s window is at most
  `RATE_LIMIT_PER_MINUTE`, whatever the number of worker processes.
- R2 Client-visible behaviour is unchanged: the same 429 envelope and headers (`Retry-After`, `X-RateLimit-*`,
  `X-Request-ID`), the same exempt paths, the same `TRUSTED_PROXY_HOPS` handling of `X-Forwarded-For`.
- R3 A store failure never turns into a 5xx for the client (see the failure-mode table for what it does instead).
- R4 The store stays bounded under many distinct clients (100,000 keys tested; its size measured).

Non-functional (measured numbers only; TBD-measure until M2/M5):

- N1 Baseline allowance with `--workers 2` and `RATE_LIMIT_PER_MINUTE + 50` requests in 60 s: TBD-measure (M2,
  5 repeats). Expected near 2x the limit, not assumed.
- N2 Per-request cost of the shared check, p50/p95, with 2 and 4 processes: TBD-measure (M2 on a prototype of
  the store, M5 on the final code). The budget is set from that measurement plus a stated margin, in the ADR.
- N3 No new dependency: `sqlite3` is in the standard library.

## Non-goals

- A limit across machines or regions (several Fly machines): each machine has its own store. P2 measures the
  options for that; new infrastructure is NEEDS-USER.
- Per-route or per-API-key limits, quotas, billing.
- Protection against a distributed attack: that belongs at the edge.

## Options

| Option                                                   | Cost per request                          | Complexity                                              | On failure                                                              | Operational burden                                                                                                                                                           |
| -------------------------------------------------------- | ----------------------------------------- | ------------------------------------------------------- | ----------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| (a) Divide the limit by the number of workers            | none                                      | trivial                                                 | nothing to fail                                                         | none, but wrong: the kernel does not spread one client's connections evenly, so a client gets anywhere between limit/N and limit, and keep-alive pins a client to one worker |
| (b) Shared SQLite file (WAL) on the machine's local disk | one short write transaction (TBD-measure) | moderate: one table, one transaction per check, a sweep | the store can be locked, corrupt, read-only or full: each handled below | a file per machine; nothing to run                                                                                                                                           |
| (c) Edge limit (Fly proxy, a CDN)                        | none in the app                           | configuration outside the repo                          | the edge's behaviour                                                    | new infrastructure or a paid feature: NEEDS-USER                                                                                                                             |
| (d) Redis                                                | a network round trip                      | a new service, client library and credentials           | Redis down: same choice as (b)                                          | a service to run and secure; rejected unless (b) fails its budget                                                                                                            |

## Decision

(b) for production behind a `RateLimitStore` interface, with `InMemoryStore` (today's behaviour, for development
and one worker) and `SQLiteStore` (production). The store is chosen by a setting; the default stays in-memory
until the M5 measurement meets the budget, then production configuration switches it on.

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

A setting selects the store (`RATE_LIMIT_STORE=memory|sqlite`, `RATE_LIMIT_STORE_PATH`). Ship with `memory` as the
default; switch production to `sqlite` after M5 meets the budget. Rollback: set `memory` and restart; the SQLite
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

## Pre-mortem (written before closing D1)

To be filled at M8.

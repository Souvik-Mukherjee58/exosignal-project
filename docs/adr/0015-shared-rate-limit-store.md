# ADR 0015: One rate limit per machine, counted in a shared SQLite file

Status: Accepted (2026-12-28)
Design doc: [docs/design/d1-rate-limiting.md](../design/d1-rate-limiting.md). Runbook:
[docs/runbooks/rate-limiting.md](../runbooks/rate-limiting.md).

## Context

The limiter kept its sliding log in each worker's memory, and the image starts two workers. One client therefore got
the limit once per worker: measured, 240 of 480 requests passed with a limit of 120, in 5 of 5 repeats. A shared store
existed behind a setting, but the default was still `memory`, so a deployment that set nothing had the leak.

## Decision

1. `RATE_LIMIT_STORE` defaults to `sqlite`: every worker on a machine counts in one WAL file, one
   `BEGIN IMMEDIATE` transaction per check. The window stays the exact sliding log, so the 429 response and its headers
   are unchanged.
2. The check runs in a dedicated worker thread, never on the event loop.
3. A check the store cannot answer counts in the worker's own memory instead. It never becomes a 5xx, and it is counted
   by reason at `/metrics` and logged.
4. The file is disposable. A corrupt, deleted or replaced file is recreated while the app runs, under a file lock, so
   workers always end up in the same file.

## Budget

Measured on 2026-12-28 (method, machine and full table in the design doc), 2 workers:

| What                                       | Measured              | Budget    |
| ------------------------------------------ | --------------------- | --------- |
| Allowed per client per 60 s, limit 120     | 120 in 5 of 5 repeats | the limit |
| Added p50 per request, sqlite minus memory | about 0.6 ms          | 2 ms      |
| Added p95 per request, sqlite minus memory | at most 1.3 ms        | 5 ms      |

The latency budgets are the measured values with a margin of about 3x to 4x for slower CPUs. Production hardware has not
been measured.

## Alternatives considered

- **Divide the limit by the number of workers.** Nothing to fail, but connections are not spread evenly (one worker took
  40 of 40 in a measured case), so a client would get anything from half the limit to the limit. Rejected.
- **Redis.** Needed only when machines must share a limit. For one machine it adds a network hop, a service and a
  credential. Not chosen here.
- **A limit at the edge.** Configuration outside the repository, possibly paid. Not chosen here.
- **Keep `memory` as the default and set `sqlite` in the deployment files.** Rejected: forgetting the setting brings the
  leak back silently.
- **Fixed window, sliding counter or GCRA.** Cheaper, but each can pass more than the limit in some 60 s window.

## Limits

- One limit per machine: N machines allow N x the limit.
- Local disk only; SQLite locking is not reliable on network file systems.
- The shared window uses wall-clock time, so a clock step shifts it by the step, for at most 60 s.
- During a store outage the limit is per worker again (at most workers x limit).
- `/metrics` counters are per worker; `worker_pid` says which one answered.

## Rollback

Set `RATE_LIMIT_STORE=memory` and restart. The file holds at most the last minutes of request times and client addresses
and can be deleted.

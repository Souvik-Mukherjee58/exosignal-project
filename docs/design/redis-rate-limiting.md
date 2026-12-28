# One rate limit for several machines (Redis)

Status: implemented, off by default (2026-12-28). Owner: backend. Builds on [D1](d1-rate-limiting.md). Decision:
[ADR 0016](../adr/0016-redis-rate-limit.md). Runbook: [rate-limiting.md](../runbooks/rate-limiting.md).

## Problem

Since D1 the workers of one machine share a limit through a SQLite file. Two machines have two files, so a client gets the
limit twice: with a limit of 20, two machines allowed 40 in 20 of 20 repeats (`test_two_machines_with_sqlite_only_allow_it_twice`).

## Options

| Option                                  | For                                                                 | Against                                                          |
| --------------------------------------- | ------------------------------------------------------------------- | ---------------------------------------------------------------- |
| **Redis** (chosen)                      | atomic scripts, keys that expire by themselves, answers from memory | one more service, and a credential                               |
| Postgres                                | exact with a row lock per client                                    | the project has no database server; a disk write per request     |
| Limit at the edge (proxy or CDN)        | no code; stops traffic before it reaches the app                    | configured outside the repository, often paid, not testable here |
| Limit divided by the number of machines | nothing to run                                                      | wrong whenever traffic is uneven or a machine stops              |

For the algorithm: a fixed window or a token bucket would need less memory, but the limit would mean something different
from the other two stores. The sorted set keeps the exact sliding log, at most `limit` entries per client.

## Decision

- `RATE_LIMIT_STORE=redis` with `REDIS_URL` counts in Redis. The default stays `sqlite`.
- One Lua script removes old entries, counts and records. Redis runs scripts one at a time, so no two machines take the last
  slot. The script uses Redis's clock, so machine clocks do not matter.
- Every wait is bounded: `RATE_LIMIT_REDIS_TIMEOUT` (0.25 s) to connect and again to answer, with no retries.
- When Redis does not answer, the check counts in the machine's SQLite file, and in the worker's memory if that fails too.
  A request never gets a 5xx because of the limiter.
- After a failure a worker leaves Redis alone for 1 second, then one request tries again. An outage costs one slow request
  per worker per second, and recovery needs no restart.
- Up to 8 checks per worker wait for Redis at the same time, in threads of their own.

```mermaid
flowchart LR
    R[Request] --> Q{Redis failed in the last second?}
    Q -- no --> S[Lua script in Redis]
    S -- answer --> D[Allow or 429]
    S -- timeout or error --> L[SQLite file of this machine]
    Q -- yes --> L
    L -- answer --> D
    L -- error --> M[Memory of this worker]
    M --> D
```

## Failure modes

| Failure                                                        | Effect                                                                                           | Seen as                                            |
| -------------------------------------------------------------- | ------------------------------------------------------------------------------------------------ | -------------------------------------------------- |
| Redis down or unreachable                                      | limit per machine; N machines allow N x the limit                                                | `redis.available` 0, event `rate_limit_redis_down` |
| Redis hangs                                                    | the same, plus up to 0.25 s on one request per worker per second                                 | `errors.redis_timeout`                             |
| Redis's clock steps back                                       | entries stay longer by the size of the step: stricter, never looser                              | -                                                  |
| Redis restarts empty                                           | every client starts a new window                                                                 | `rate_limit_redis_up`                              |
| Redis goes down or comes back                                  | the two counts are separate, so a client can get up to one extra limit per machine at the change | -                                                  |
| Wrong password, memory full, read-only replica                 | limit per machine                                                                                | `errors.redis_error`                               |
| Redis evicts keys (`maxmemory-policy` other than `noeviction`) | a client whose key is evicted starts a new window                                                | nothing: set `noeviction`                          |
| An answer is lost after Redis recorded the request             | it is counted in Redis and on the machine: stricter, never looser                                | `errors.redis_timeout`                             |

Client addresses are stored in Redis as keys, for one window (60 s).

## Measured

`python scripts/measure_rate_limit.py --repeats 20 --stores memory sqlite redis --workers 2 --machines 1`, then `--repeats 20
--stores sqlite redis --workers 2 --machines 2`. 2026-12-28, AMD Ryzen 7 8840HS (8 cores, 16 threads), 32 GB RAM, Windows 11, Python 3.11.15,
Redis 7.4.7 in Docker Desktop on the same machine. Limit 120, 20 repeats, 1000 latency requests per repeat. One client
sent 240 requests to every worker at the same time.

| Store  | Machines | Allowed, in 20 of 20 repeats | p50, range over repeats | p95, range over repeats |
| ------ | -------- | ---------------------------- | ----------------------- | ----------------------- |
| memory | 1        | 240                          | 0.71-1.48 ms            | 1.00-2.61 ms            |
| sqlite | 1        | 120                          | 1.12-2.31 ms            | 1.69-4.09 ms            |
| redis  | 1        | 120                          | 2.17-3.99 ms            | 3.25-6.12 ms            |
| sqlite | 2        | **240**                      | 1.77-2.42 ms            | 3.13-4.33 ms            |
| redis  | 2        | **120**                      | 3.64-3.93 ms            | 5.19-6.18 ms            |

No check fell back. Docker Desktop's network adds to the Redis figures. In production
the distance to Redis decides, and that was not measured.

Every test in `test_rate_limit_redis.py` and every multi-process test of the limiter was run 20 times: 719 of 720 passed. The one
failure was a test that compared Redis's clock with this computer's. Docker Desktop's clock steps back by about 0.8 s roughly
twice a minute (sampled for 400 s). The two tests that depended on it now read Redis's clock only, and each passed 100 of 100.

## Tests

`backend/tests/test_rate_limit_redis.py` uses a real Redis: a container started by the test, or the service container of the
CI job. Redis is killed with `docker kill` under load, frozen with `docker pause`, and started again.

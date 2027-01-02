# Runbook: rate limiting

Decision: [ADR 0015](../adr/0015-shared-rate-limit-store.md). Design: [d1-rate-limiting.md](../design/d1-rate-limiting.md).

Each client address gets `RATE_LIMIT_PER_MINUTE` requests per 60 s on each machine. The machine's workers count in one
SQLite file: `RATE_LIMIT_STORE_PATH`, or `<temp dir>/exosignal-ratelimit-<port>.sqlite3`. If a worker cannot use the file,
it counts alone and the API keeps answering, so the worst case is workers x limit, not an outage.

## Look first

`GET /metrics`, `subsystems.rate_limit`. The counters belong to the worker that answered (`worker_pid`) and start at 0 when
it starts, so ask several times to see every worker.

| Field             | Healthy                | Otherwise                                                                |
| ----------------- | ---------------------- | ------------------------------------------------------------------------ |
| `store`           | `sqlite`               | `memory`: someone set `RATE_LIMIT_STORE=memory`; the limit is per worker |
| `fallback_checks` | not increasing         | the shared limit is not enforced for these checks; see the reason below  |
| `store_errors`    | `{}` or not increasing | the reasons, counted: see "Fallback alarm"                               |
| `rejected`        | some                   | a sharp rise: one busy client, or see "Everyone gets 429"                |

## Fallback alarm

Alert on any increase of `fallback_checks`, or on this log line (at most one a minute per reason and worker):

```
{"level": "WARNING", "logger": "app.rate_limit_middleware", "message": "Rate-limit store unavailable (locked); counting in this worker only: rate-limit store unavailable (locked): database is locked", ...}
```

| Reason                    | Meaning                                                                                          | Action                                                                                                        |
| ------------------------- | ------------------------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------- |
| `locked`                  | another process held the write lock longer than `RATE_LIMIT_STORE_BUSY_TIMEOUT` (default 0.25 s) | see "Lock contention"                                                                                         |
| `readonly`, `unavailable` | the directory or file cannot be written or opened                                                | make the temp directory writable, or point `RATE_LIMIT_STORE_PATH` at a writable local directory, and restart |
| `full`                    | the disk is full                                                                                 | free space; checks recover without a restart                                                                  |
| `corrupt`                 | the file was damaged while in use                                                                | none: the next check recreates it; if it repeats, see "Corrupt file"                                          |
| `error`                   | any other SQLite error                                                                           | read the end of the log line; delete the file as in "Reset"                                                   |

## Lock contention

A check holds the lock for well under a millisecond, so a long lock comes from outside: someone opened the file in a
`sqlite3` shell with an open transaction, a backup tool reads it, or the disk is stalled. While it lasts, each limited
request waits up to the busy timeout and then counts locally; `/health` and `/ready` are not affected.

1. Find the process: `fuser <file>` or `lsof <file>`.
2. Close it. Checks return to the shared file by themselves, and `fallback_checks` stops increasing.

## Corrupt file

The app repairs this by itself: the first worker to notice moves the file aside, creates a new one, and logs

```
{"level": "ERROR", "logger": "app.rate_limit_store", "message": "Rate-limit store /tmp/exosignal-ratelimit-8000.sqlite3 was unreadable (file is not a database): moved to /tmp/exosignal-ratelimit-8000.sqlite3.corrupt-20261228T064720772066Z and recreated", ...}
```

Clients start a new window. The `.corrupt-*` file is kept for inspection; it contains client IP addresses, so delete it
when you are done. More than one in a day points at the disk.

## Everyone gets 429

If unrelated clients are rejected together, they are being counted as one address: `TRUSTED_PROXY_HOPS` does not match the
number of proxies that append to `X-Forwarded-For` (Fly: 1). Fix the setting and restart.

## Redis (several machines)

With `RATE_LIMIT_STORE=redis` all machines share one count. `/metrics` then has `subsystems.rate_limit.redis`, per worker:

| Field             | Healthy                | Otherwise                                                                   |
| ----------------- | ---------------------- | --------------------------------------------------------------------------- |
| `available`       | 1                      | 0: this worker counts on its own machine and tries Redis again every second |
| `fallback_checks` | not increasing         | requests counted per machine                                                |
| `errors`          | `{}` or not increasing | see below                                                                   |

Alert when `available` is 0 for more than a minute, or on the log event `rate_limit_redis_down`.

| Error               | Meaning                                     | Action                                                                  |
| ------------------- | ------------------------------------------- | ----------------------------------------------------------------------- |
| `redis_unreachable` | refused, or the connection was cut          | is Redis running, and is `REDIS_URL` the current address?               |
| `redis_timeout`     | no answer within `RATE_LIMIT_REDIS_TIMEOUT` | is Redis overloaded, or in another region?                              |
| `redis_error`       | Redis refused the command                   | read the Redis log: wrong password, memory full, or a read-only replica |

**During an outage** the API keeps answering, and a client can get the limit once per machine. If that is too much, lower
`RATE_LIMIT_PER_MINUTE` or run one machine. When Redis is back, the workers return to it by themselves within a second of
their next request and log `rate_limit_redis_up`. No restart is needed.

**The app does not start** and the error says "needs REDIS_URL": the secret is missing or does not start with `redis://` or
`rediss://`.

**Stop using Redis:** set `RATE_LIMIT_STORE=sqlite` and restart.

## Check two machines locally

These are local containers, not a cloud deployment. They need Docker and nothing else:

```
python scripts/verify_two_machines.py --repeats 1 --stacks 1
```

The script starts two backends, Redis and nginx, kills Redis and one backend while requests run, prints what one client got, and removes
the containers. It ends with "All checks held", or with `FAILED:` and what it saw; above that it prints the status, headers and body of
each answer it rejected, and the last errors of nginx. An answer without `X-Machine-ID` came from nginx, not from a backend.

If it was interrupted, remove what is left: `docker compose ls` shows projects named `exosignal-2m-...`; run
`docker compose -p <project> down -v` for each.

**Which machine answered?** Set `MACHINE_ID` to a different name on each machine and read the header `X-Machine-ID`. `/metrics` shows one
worker of one machine per request, so read it several times.

**One machine died:** the other one serves alone and the shared limit still holds. Start the machine again; nothing needs a reset.

## Reset, and rollback

- Reset every client's window: delete the `.sqlite3` file. On Linux this is safe while the app runs, and the workers create a
  new file together. On Windows, stop the app first.
- Rollback to per-worker counting: set `RATE_LIMIT_STORE=memory` and restart. Two workers then allow twice the limit.

The log lines above are from a drill against a real server on 2026-12-28, shortened, with the paths replaced by the
production ones.

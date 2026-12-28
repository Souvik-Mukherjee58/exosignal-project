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

## Reset, and rollback

- Reset every client's window: delete the `.sqlite3` file. On Linux this is safe while the app runs, and the workers create a
  new file together. On Windows, stop the app first.
- Rollback to per-worker counting: set `RATE_LIMIT_STORE=memory` and restart. Two workers then allow twice the limit.

The log lines above are from a drill against a real server on 2026-12-28, shortened, with the paths replaced by the
production ones.

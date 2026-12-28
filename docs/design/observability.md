# Observability that is tested

Status: implemented (2026-12-28). Owner: backend. Runbook: `docs/runbooks/observability.md`.

## Problem

An alert is only worth something if it fires. On `main`:

| Situation                      | Metric                            | Log              | Gap                                           |
| ------------------------------ | --------------------------------- | ---------------- | --------------------------------------------- |
| Client gets 429                | `rejected`                        | request log line | none                                          |
| Shared store does not answer   | `fallback_checks`, `store_errors` | free text        | nothing stable to match on                    |
| Corrupt store recreated        | **none**                          | free text        | not visible at `/metrics`                     |
| Promotion or rollback succeeds | history file                      | **none**         | no log line                                   |
| Promotion or rollback fails    | **none**                          | **none**         | only the operator who ran the command sees it |
| Artifact does not load         | `duckdb.status`                   | free text        | nothing stable to match on                    |

## Options

| Option                                                            | Trade-off                                                   |
| ----------------------------------------------------------------- | ----------------------------------------------------------- |
| **Named events in the JSON log, counters at `/metrics`** (chosen) | small; works with any log tool                              |
| Prometheus client library                                         | standard format and types, but a new dependency             |
| Match on message text                                             | no change, but rewording a message silently breaks an alert |

## Decision

1. `app/events.py` lists the event names. `log_event` writes the name to the field `event`.
2. New counter `rate_limit.store_recreated`.
3. `ModelRegistry.promote` and `rollback` log success and failure. `python -m app.registry_cli` writes the events to stderr
   as JSON; its stdout is unchanged.
4. A test makes each event happen, and two tests fail if an event or a metric has no row in the runbook.

A failed promotion has no metric: it runs in its own process, which ends before anything could read a counter.

## Failure modes

| Failure                                    | Effect                                                              |
| ------------------------------------------ | ------------------------------------------------------------------- |
| `JSON_LOGS=false`                          | no `event` field; the text log is for development                   |
| A worker restarts                          | its counters start at 0: alert on growth, not on the absolute value |
| `/metrics` is read through a load balancer | each read shows one worker; `scope` says so                         |

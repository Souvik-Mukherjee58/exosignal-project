# Runbook: metrics and log events

Design: [docs/design/observability.md](../design/observability.md). Every row below is checked by
`backend/tests/test_observability_events.py`: the event or counter fires when the thing happens.

Metrics are at `GET /metrics`, under `subsystems`. Log events are JSON lines with the field `event`; match on that field,
not on the message. Each worker process reports its own rate-limit counters, and they start at 0 when it starts.

## Log events

| Event                        | Level   | What happened                                                                                             | What to do                                                                                                           |
| ---------------------------- | ------- | --------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------- |
| `artifact_load_failed`       | ERROR   | the model, the catalog or the pointer could not be loaded; the app did not start, or `/ready` answers 503 | read the message; roll back the release or the promotion ([model promotion](model-promotion.md))                     |
| `promotion_history_invalid`  | ERROR   | the promotion history does not verify; the app still serves the checked version                           | "History is broken" in [model promotion](model-promotion.md)                                                         |
| `model_promotion_failed`     | ERROR   | a promotion or rollback stopped; the message says why                                                     | fix the cause and run the command again; `verify` shows the current state                                            |
| `model_rolled_back`          | WARNING | the active version went back to an earlier one                                                            | restart the app if it was not restarted; find out why the version was bad                                            |
| `model_promoted`             | INFO    | a new version is active on disk                                                                           | restart the app; check `model_registry.model_active_version_info`                                                    |
| `rate_limit_store_fallback`  | WARNING | the shared store did not answer; the worker counted alone                                                 | see `rate_limit.store_errors` below; logged at most once a minute per reason                                         |
| `rate_limit_store_recreated` | ERROR   | the store file was corrupt; it was moved aside and a new one started                                      | nothing for one event; if it repeats, check the disk                                                                 |
| `rate_limit_redis_down`      | WARNING | with `RATE_LIMIT_STORE=redis`: Redis did not answer this worker; the limit is per machine until it does   | "Redis (several machines)" in [rate limiting](rate-limiting.md); logged at most once a minute while Redis stays down |
| `rate_limit_redis_up`        | WARNING | Redis answers this worker again; the limit is shared by all machines                                      | nothing; if the pair keeps repeating, check the network path to Redis                                                |

## Metrics to alert on

| Metric                                         | Alert when                   | What to do                                                                                                     |
| ---------------------------------------------- | ---------------------------- | -------------------------------------------------------------------------------------------------------------- |
| `duckdb.status`                                | not `ok`                     | the catalog is not loaded: see `artifact_load_failed`                                                          |
| `shap_explainer.status`                        | not `ok`                     | explanations answer 503; `model_mismatch` means the model and the catalog are from different builds: roll back |
| `model_registry.model_promotion_history_valid` | 0                            | see `promotion_history_invalid`                                                                                |
| `rate_limit.fallback_checks`                   | grows                        | the limit is counted per worker, so clients can get up to workers x limit; see `rate_limit.store_errors`       |
| `rate_limit.store_recreated`                   | grows                        | see `rate_limit_store_recreated`                                                                               |
| `rate_limit.redis.available`                   | 0 for more than a minute     | see `rate_limit_redis_down`; reported only with `RATE_LIMIT_STORE=redis`                                       |
| `rate_limit.rejected`                          | grows much faster than usual | one client: nothing. Many clients: check `TRUSTED_PROXY_HOPS`, or raise the limit                              |

`rate_limit.store_errors` counts fallbacks by reason:

| Reason                    | What to do                                                      |
| ------------------------- | --------------------------------------------------------------- |
| `locked`                  | another process held the file too long: check disk load         |
| `full`                    | free disk space                                                 |
| `readonly`, `unavailable` | make `RATE_LIMIT_STORE_PATH` writable for the app's user        |
| `corrupt`, `error`        | read the log line; the file is disposable, so it can be deleted |

## Other metrics

For reading, not for alerts.

| Metric                                                                                     | Meaning                                                                                |
| ------------------------------------------------------------------------------------------ | -------------------------------------------------------------------------------------- |
| `duckdb.artifact_version`, `duckdb.catalog_records`                                        | what is served                                                                         |
| `shap_explainer.model_file`, `shap_explainer.n_features`, `shap_explainer.model_check`     | the explanation model and its startup check                                            |
| `model_registry.status`, `model_registry.registered_versions`, `model_registry.promotions` | the local registry index; `not_initialized` is normal before the first promotion       |
| `model_registry.model_active_version_info`                                                 | the version this process serves                                                        |
| `rate_limit.scope`, `rate_limit.store`                                                     | counters are per worker; which store is configured                                     |
| `rate_limit.worker_pid`                                                                    | which worker answered (added with the shared default store)                            |
| `rate_limit.redis.fallback_checks`, `rate_limit.redis.errors`                              | checks counted on this machine while Redis was away, and the failed attempts by reason |
| `rate_limit.allowed`                                                                       | requests let through                                                                   |
| `rate_limit.check_seconds`                                                                 | how long the checks take, as a histogram                                               |

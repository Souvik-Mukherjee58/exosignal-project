# D4: Request path correctness: listings and version swaps

Status: implemented (2026-12-28). Owner: backend. No ADR: ADR 0009 (one resolved version per process) still holds;
this makes it hold per request when a version is reloaded.

## Problem

1. The catalog listings combine up to ten parameters into SQL. The tests check chosen examples, so a wrong
   combination could return wrong rows without failing anything.
2. A request asks for "the served version" several times: the ETag middleware, the endpoint and the explainer each
   call a singleton. `CatalogQueryEngine.reload_instance()` can replace the engine between two of those calls.

Measured on `main` (10 swaps between two versions, 6 threads sending requests, 246 responses):

- 24 responses had one version's body under the other version's ETag. Clients and proxies may keep such a response for
  an hour, and revalidating it answers 304, so the wrong body stays.
- 22 responses matched neither version: after a reload, explanations still came from the first version's model.
- `get_instance()` waited up to 183 ms, because a reload held the lock while it loaded the new catalog. The ETag
  middleware calls it on the event loop, so every request of the worker waited.

Production changes version by restarting (ADR 0009), and nothing in the API calls `reload_instance()` today. The defect
appears the day someone adds a hot reload; the tests make that safe to do.

## Options for a consistent version

| Option                                                    | Trade-off                                                                                                                            |
| --------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------ |
| (a) Pass the engine from the middleware to every endpoint | explicit, but every endpoint, helper and test changes, and a new endpoint can forget it                                              |
| (b) Pin the engine in a context variable for the request  | one middleware; `get_instance()` answers with the pinned engine, so existing and new code is covered; the dependency is less visible |
| (c) Remove `reload_instance()`                            | nothing to fix, but tests and operators use it, and a hot reload would bring the bug back                                            |
| (d) Stop accepting requests during a swap                 | consistent, but every swap is an outage                                                                                              |

## Decision

(b). `ServedVersionMiddleware` pins the loaded engine for the request. The pin reaches the inner middleware and the worker
threads because both copy the context.

- The explainer belongs to a version: `SHAPExplainer.get_instance()` returns the one of the caller's engine. The previous
  version's explainer is kept, so requests that started before a swap do not load a model again.
- `reload_instance()` loads outside the lock and publishes the new engine at the end.
- Memory: during and after a swap, up to two explainers stay loaded. The old engine is closed when its last request ends.

## Closing the replaced engine

The first version of this change let Python free the old engine when nothing referred to it any more. That crashed the
process now and then. The last reference could go on any request thread or inside a garbage collection, and DuckDB 2.0.0
then destroyed its database there. Seen: an access violation, an abort with `Critical nanobind error` (nanobind is the
library behind DuckDB's Python module), and once an engine without its attributes, answered as HTTP 500.

`pinned()` now counts the requests that use an engine. `reload_instance()` marks the old engine as replaced, and the last
request to leave it closes the connection in an ordinary call. If DuckDB refuses because something outside a request
still uses the connection, that is logged and the request succeeds.

Runs of 60 seconds, each repeating the body of `test_requests_during_a_swap_see_exactly_one_version` with application
logging off, 4 to 8 processes at a time:

| Code                                                          | Runs that crashed |
| ------------------------------------------------------------- | ----------------- |
| `main` (a reload holds the lock while it loads)               | 0 of 8            |
| This branch before the fix                                    | 9 of 15           |
| Before the fix, with every old engine kept in memory          | 0 of 3            |
| Before the fix, swapping two loaded engines, nothing is freed | 0 of 3            |
| This branch                                                   | 0 of 16           |

What is not known: the exact defect inside DuckDB. A stress test of DuckDB alone (create, query and free connections
while collecting garbage, 50 seconds) did not reproduce it, so nothing was reported upstream.

## Correct listings

`tests/test_catalog_oracle.py` compares the engine and the endpoints with a pandas oracle over the same Parquet file, for
generated combinations of every parameter: the same rows, values and order, and pages that add up to the oracle's total.
No difference was found. Two deliberate defects were tried to check the oracle itself: a missing pair of parentheses
around an `OR`, and a missing tie-break on the name. It finds both. The first version of the generator missed the second
one, because it rarely left the score range open; half of the examples now do.

The list endpoints return no total, so "consistent totals" means the sum of the pages.

## Failure modes

| Failure                                              | Mitigation                                                 | Test                                                                |
| ---------------------------------------------------- | ---------------------------------------------------------- | ------------------------------------------------------------------- |
| The version changes between two reads of one request | the pin                                                    | test_requests_during_a_swap_see_exactly_one_version (x20)           |
| The explainer describes another version's model      | one explainer per version, checked against its own catalog | the same test: explanation, comparison and recommendation responses |
| A slow load blocks requests                          | the load runs outside the lock                             | test_requests_are_answered_while_a_new_version_loads                |
| The new version cannot be loaded                     | the error reaches the caller; the current engine stays     | test_an_explicit_reload_resolves_again_and_fails_closed             |
| A replaced engine is freed at a random moment        | the last request closes it                                 | tests/test_engine_lifetime.py                                       |
| The pinned engine is closed (shutdown)               | the pin is ignored and `get_instance()` behaves as before  | covered by the existing dropped-connection tests                    |

## Measured

The same script on `main` and on this branch, 2026-12-28, AMD Ryzen 7 8840HS (8 cores, 16 threads), 32 GB RAM, Windows 11,
Python 3.11.15: 10 swaps, 6 request threads, both versions in a temporary directory.

|                                   | `main`   | this branch |
| --------------------------------- | -------- | ----------- |
| Responses                         | 246      | 425         |
| Body matches neither version      | 22       | 0           |
| ETag names the other version      | 24       | 0           |
| Longest wait for `get_instance()` | 182.8 ms | 0.1 ms      |

## Rollback

Revert the commit. No data or configuration changes.

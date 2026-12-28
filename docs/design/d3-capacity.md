# D3: Capacity baseline

Status: implemented (2026-12-28). Owner: backend.

## Problem

The repository had k6 scripts and a budget (p95 below 150 ms, errors below 1%) but no measurement. Nobody knew how many
requests per second one machine answers, and a change that halved it would have passed CI.

## Options

| Option                                                       | Trade-off                                                                   |
| ------------------------------------------------------------ | --------------------------------------------------------------------------- |
| **k6 against the production image, on one machine** (chosen) | uses the existing `loadtest/capacity.js`; the load generator shares the CPU |
| In-process test client (`scripts/run_loadtest.py`)           | fast, but skips the network, uvicorn and the worker processes               |
| k6 against the deployed app                                  | the real machine, but it costs money and disturbs users                     |

For the CI limit:

| Option                                                              | Trade-off                                                   |
| ------------------------------------------------------------------- | ----------------------------------------------------------- |
| **One fixed rate against a p95 measured on the CI runner** (chosen) | about a minute; the runner type must stay the same          |
| Search for the highest rate in CI                                   | noisier and several minutes long                            |
| Measure `main` and the branch in the same job                       | no stored baseline, but two image builds and twice the time |

## Decision

- `scripts/capacity_baseline.py curve` offers a rising rate to 1 and to 2 workers and reports the highest one inside the
  budget. It is run by hand; the result is in `reports/capacity_baseline.json`.
- `scripts/capacity_baseline.py smoke` runs in CI as the job "Capacity Smoke Test". It offers 50 requests per second to 2
  workers, three times for 10 s. It fails when the median p95 is over `p95_ms` x `max_ratio` in
  `loadtest/ci_baseline.json`, when any request fails, or when less than 95% of the rate is served.
- The job is not a required check. Making it one is a branch protection setting.
- The k6 image is pinned to 0.55.0.

## Result

`python scripts/capacity_baseline.py curve`, 2026-12-28. AMD Ryzen 7 8840HS (8 cores, 16 threads), 32 GB RAM, Windows 11,
Docker Desktop. 10 s per rate, rate limiter off, three repeats.

| Workers | Highest rate inside the budget, per repeat | p95 at that rate    | First rate outside it    |
| ------- | ------------------------------------------ | ------------------- | ------------------------ |
| 1       | 75, 75, 75 requests/s                      | 28.3, 29.2, 27.5 ms | 100 requests/s           |
| 2       | 125, 125, 100 requests/s                   | 84.9, 69.9, 42.3 ms | 150, 150, 125 requests/s |

The knee is sharp: with 1 worker the p95 goes from under 30 ms at 75 requests/s to over 650 ms at 100. The second worker adds
between a third and two thirds, not double.

The Fly machine in `backend/fly.toml` has one shared CPU and was not measured. Expect less there.

On the CI runner (GitHub `ubuntu-latest`, 2026-12-28) the smoke test measured a p95 of 9.9 to 10.1 ms, 10.6 to 10.9 ms and 8.7
to 9.2 ms in three runs. The baseline is 10 ms and the job fails above 2.5 times that, 25 ms.

The smoke test was checked against a deliberately slower image (10 ms of extra CPU each time a request asks for the query
engine). It passed the normal image (median p95 19.4 ms) and failed the slow one (283.7 ms).

## Failure modes

| Failure                                                   | Effect                                       | What to do                                                                                |
| --------------------------------------------------------- | -------------------------------------------- | ----------------------------------------------------------------------------------------- |
| GitHub changes the runner hardware                        | the job fails, or stops noticing regressions | measure again: take the p95 from the `capacity-smoke` artifacts of several runs on `main` |
| One slow moment on a shared runner                        | none: the median of three is compared        | -                                                                                         |
| A regression below the limit                              | not noticed                                  | run `curve` before and after a risky change                                               |
| A slower query on an endpoint `capacity.js` does not call | not noticed                                  | add the endpoint to `capacity.js` and measure again                                       |

# Frontend end-to-end tests

Status: implemented (2026-12-28). Owner: frontend.

## Problem

The frontend tests replace the API with fixtures, and the backend tests never open a page. A renamed field, a wrong route or a
build that does not start in a browser passes both.

## Options

| Option                                                | Trade-off                                                   |
| ----------------------------------------------------- | ----------------------------------------------------------- |
| **Playwright, built frontend, real backend** (chosen) | tests what users get; needs Python and a browser in the job |
| Playwright with a mocked API                          | faster, but repeats the gap                                 |
| More component tests                                  | no browser, no build, no proxy                              |

## Decision

- `frontend/e2e/app.e2e.js` runs in headless Chromium against `vite preview` (the built files) and a real `uvicorn` with the
  committed catalog. Expected values are read from the API during the test; none is written down.
- Covered: load the catalog, filter it, open a planet and its explanation, draw the dashboard, and the error state when the
  API is down (a second preview whose API port is closed).
- A test also fails on any uncaught error in the page. There are no automatic retries.
- At most 2 browsers run at the same time. With Playwright's default (8 on a 16-thread computer) they compete with the one backend and
  the dashboard test sometimes exceeds the 5 s limit of an assertion. Measured on `main` (109292e) on 2026-12-30, that test repeated 32
  times (`npx playwright test -g "draws every panel" --repeat-each 32`, AMD Ryzen 7 8840HS, Windows 11): 5 failures with 8 workers, none with 2;
  both runs took about 1.5 minutes.
- The CI job "Frontend End-to-End (Playwright)" is not a required check.
- `vite.config.js` reads the proxy target from `API_PROXY_TARGET`. The default is unchanged.

Run it: `cd frontend && npx playwright install chromium && npm run test:e2e`. Set `PYTHON` if `python` is not the backend's
interpreter.

## Failure modes

| Failure                                                          | Effect                                                    |
| ---------------------------------------------------------------- | --------------------------------------------------------- |
| Ports 4173, 4174 or 8010 are in use                              | the run stops at the start and names the port             |
| The rate limit rejects the tests                                 | cannot happen: the test backend runs with the limiter off |
| nginx or Vercel serves the files differently from `vite preview` | not covered; `scripts/smoke_test.sh` checks a deployment  |
| Another browser behaves differently                              | not covered; only Chromium is tested                      |

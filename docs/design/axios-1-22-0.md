# axios 1.22.0

Status: implemented (2026-12-28). Owner: frontend.

## Problem

`npm audit` reports GHSA-26pv-57r2-4g6r (moderate) for axios 1.0.0 to 1.21.1; the lock had 1.21.0. With a base URL that is
only a slash, `allowAbsoluteUrls` can be bypassed and a request sent to another host. CI fails on high and critical
advisories only, so it stayed green.

The app creates one client (`frontend/src/services/api.js`) and does not set `allowAbsoluteUrls`, so no request here
relied on the check. The upgrade removes the advisory instead of arguing about it.

## Options

| Option                                       | Trade-off                                                            |
| -------------------------------------------- | -------------------------------------------------------------------- |
| Pin `1.22.0` exactly                         | fixes the advisory; a later patch release needs a pull request       |
| Keep the range and refresh the lock          | the same version today, but `npm install` can move it without review |
| Leave it: moderate severity, option not used | no change to test, but the finding stays in every audit              |

## Decision

Pin 1.22.0 exactly. It no longer depends on `proxy-from-env`, which leaves the lock.

## Result

| `npm audit --audit-level=high`, 2026-12-28 | Findings   |
| ------------------------------------------ | ---------- |
| axios 1.21.0                               | 1 moderate |
| axios 1.22.0                               | 0          |

## Failure modes

| Failure                                    | Detection                                                    |
| ------------------------------------------ | ------------------------------------------------------------ |
| Error or cancellation objects change shape | the API client and hook tests, which use the installed axios |
| A newer advisory affects 1.22.0            | the CI audit step (high and critical)                        |

Rollback: revert the commit and run `npm ci`.

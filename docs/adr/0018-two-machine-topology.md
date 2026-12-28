# ADR 0018: Two backends, one Redis, one load balancer

- **Status**: Proposed; accepted when the pull request is merged
- **Date**: 2026-12-28
- **Extends**: [ADR 0016](0016-redis-rate-limit.md)
- **Design**: [docs/design/two-machines.md](../design/two-machines.md)

## Context

ADR 0016 lets several machines share a rate limit. No test ran that topology in the production image behind a load balancer.

## Decision

- A deployment with more than one machine uses this shape: identical backends without sticky sessions, one Redis that holds only the
  rate limit, and a load balancer that sends a failed GET to another backend.
- The shape is verified with Docker Compose, locally and in a CI job that is not required.
- The production Compose file and the Fly configuration stay at one machine. This ADR does not deploy anything.
- `X-Machine-ID` is sent only when `MACHINE_ID` is set.

## What local containers prove, and what they do not

| Proved                                                  | Not proved                                    |
| ------------------------------------------------------- | --------------------------------------------- |
| the limit is shared by two containers of the real image | the same on two cloud machines                |
| Redis or one backend can die without a 5xx              | behaviour of Fly's proxy when a machine stops |
| recovery needs no restart                               | latency to a Redis in the network             |

## Consequences

- One more file set to maintain, and a CI job of several minutes.
- Redis is a single point of failure for the shared limit, not for the API.
- When a backend is killed, answers it had started can be cut short. A graceful stop was not tested.

## Rollback

Nothing runs in production. Delete `deploy/two-machines/`, the script and the CI job; leave `MACHINE_ID` unset.

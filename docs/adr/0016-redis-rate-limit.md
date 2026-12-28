# ADR 0016: Redis for a rate limit shared by several machines

- **Status**: Proposed; accepted when the pull request is merged
- **Date**: 2026-12-28
- **Extends**: [ADR 0015](0015-shared-rate-limit-store.md)
- **Design**: [docs/design/redis-rate-limiting.md](../design/redis-rate-limiting.md)

## Context

ADR 0015 made the limit exact on one machine. Two machines still allow a client twice the limit.

## Decision

- Redis holds the count when `RATE_LIMIT_STORE=redis`. Use it only when more than one machine runs.
- The default stays `sqlite`: one machine needs no extra service.
- If Redis does not answer, each machine falls back to its SQLite limit. The API stays up and the limit gets looser; it does
  not reject requests because Redis is down.
- `REDIS_URL` is a secret. The app never logs it.

## Alternatives

- **Postgres**: also exact, but there is no database server here, and each request would cost a disk write.
- **Limiting at the edge**: stops traffic earlier, but it is configured outside the repository, is often paid, and cannot be
  tested here. It can be added in front later without changing this.

## Consequences

- A new dependency, `redis` 8.2.1 (Python client), loaded only when it is used.
- A new service to run, watch and pay for in a deployment with several machines.
- Each check costs a network round trip. The measured cost on one machine is in the design doc; in production the distance to
  Redis decides, so put it in the same region.

## Rollback

Set `RATE_LIMIT_STORE=sqlite` and restart. Nothing in Redis needs to be kept.

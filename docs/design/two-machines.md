# Two backends behind a load balancer

Status: implemented (2026-12-28). Owner: backend. Builds on [redis-rate-limiting.md](redis-rate-limiting.md). Decision:
[ADR 0018](../adr/0018-two-machine-topology.md). Runbook: [rate-limiting.md](../runbooks/rate-limiting.md).

**Everything here ran in local containers, not a cloud deployment.**

## Problem

The shared limit was tested with two servers on one computer, each asked directly. Nothing tested it through a load balancer, in
the production image, while Redis or a whole backend goes away. It was also impossible to see which machine answered.

## Options

| Option                                              | Trade-off                                                    |
| --------------------------------------------------- | ------------------------------------------------------------ |
| **Compose: two backends, Redis and nginx** (chosen) | real image, real network and real failures; free; runs in CI |
| Two machines on Fly                                 | the real thing, but it costs money and needs secrets         |
| More in-process tests                               | faster, but no load balancer and no container that dies      |

## Decision

- `deploy/two-machines/compose.yml` starts two backends with two workers each, one Redis and one nginx that takes turns.
- `scripts/verify_two_machines.py` sends every request through nginx and checks what the table below lists.
- `MACHINE_ID` (unset by default) is returned as the header `X-Machine-ID`.
- The CI job "Two Machines Behind a Load Balancer" runs the script. It is not a required check.

```mermaid
flowchart LR
    C[Verification script] --> N[nginx]
    N --> A[backend-1, 2 workers]
    N --> B[backend-2, 2 workers]
    A --> R[(Redis)]
    B --> R
    A -. Redis down .-> SA[(SQLite 1)]
    B -. Redis down .-> SB[(SQLite 2)]
```

## Measured

`python scripts/verify_two_machines.py --repeats 20 --stacks 4 --out two-machines.json`, 2026-12-28, AMD Ryzen 7 8840HS (8 cores,
16 threads), 32 GB RAM, Windows 11, Docker Desktop. Limit 30, 120 requests per client. All checks held in 20 of 20 repeats.

| Situation                              | Requests one client got, over 20 repeats | Tolerance                                          |
| -------------------------------------- | ---------------------------------------- | -------------------------------------------------- |
| `RATE_LIMIT_STORE=sqlite`: the problem | **60** every time                        | expected 2 x the limit                             |
| `RATE_LIMIT_STORE=redis`               | **30** every time                        | none                                               |
| Redis killed while requests run        | 60-90                                    | 3 x the limit: once in Redis, once on each machine |
| Redis down                             | 60 every time                            | 2 x the limit                                      |
| Redis started again                    | 30 every time                            | none                                               |
| One backend killed while requests run  | 30 every time                            | none                                               |
| One backend left                       | 30 every time                            | none                                               |

- No answer was a 5xx.
- While Redis was down, both machines reported it at `/metrics` and logged `rate_limit_redis_down`.
- All four workers counted in Redis again 0.36-1.25 s after Redis was started.
- Killing a backend cut 6 answers short over the 20 repeats, at most one per kill. nginx had already passed on their headers, so it could
  not ask the other backend instead.

"While requests run" means a new client after every 120 requests, 160 clients for each failure in total, so some client was always
spending its limit when things broke.

## A stopped backend and nginx

The check failed once in CI on 2027-01-02: after a backend was killed, an answer came without `X-Machine-ID`. That log does not show
its status. Killing a backend again and again gave the same picture locally, with status 504 and nginx as the sender.

**Cause.** nginx 1.27.3 reads the addresses of the backends from DNS. If DNS takes the killed backend off the list while a request
still waits for it, nginx answers 502 or 504 itself and does not ask the other backend. The more requests wait at that moment, the more
fail.

| Change                                                | Why                                                                                                                     |
| ----------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------- |
| `error_page 502 504 = @again` in `nginx.conf`         | such a request starts once more, with the new list. A 5xx that a backend sends is still passed on                       |
| `max_fails=0`                                         | one failed connection cannot take the remaining backend out of turn. Alone it made the 504s more frequent               |
| both backends share the network name `backends`       | Docker answers with the running ones at once. It asked a DNS server outside Docker about a stopped container's own name |
| the script waits until nginx stops trying the backend | "one backend left" counts only then: 20 answers in a row after one try each, read from the test-only `X-Upstream-Addr`  |
| the script prints each answer it rejects              | status, headers and body, and the last errors of nginx                                                                  |

Four kills each, without the wait: 32 answers were a 504 without the `error_page` line, none with it. The checks and their limits are
the same as before.

**Redis down: 61 instead of 60.** Seen once in a local run on 2027-01-02. The name of the stopped Redis was looked up outside Docker,
3.7 s each time, and a burst took up to 58 s. The limit counts over the last 60 s, so the first requests of a slower burst no longer
count. `dns: 127.0.0.1` for the backends keeps the lookup inside Docker (0.02 s), and a burst that outlasts the window now fails with
that reason.

## Failure modes

| Failure                                                | Effect                                                                                               |
| ------------------------------------------------------ | ---------------------------------------------------------------------------------------------------- |
| A backend dies                                         | the other one takes its requests; a few answers can be cut short; clients should retry a GET         |
| Redis dies                                             | N machines allow N x the limit until it is back                                                      |
| The load balancer keeps the old address of a container | requests to it fail over to the other backend; `resolve` in `nginx.conf` asks DNS again every second |
| `TRUSTED_PROXY_HOPS` does not match the proxies        | all clients share one limit, or a client can choose its own address                                  |

## What this does not prove

- Anything about Fly: its proxy, its network, its deploys or its machine ids.
- The latency of a Redis in another building. The containers share one computer.
- Behaviour when the machines' clocks differ. All containers use the same clock; the limiter reads only Redis's.
- A network split in which a machine reaches clients but not Redis for a long time, other than Redis being down for all.

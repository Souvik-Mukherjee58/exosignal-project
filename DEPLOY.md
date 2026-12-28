# Deploying ExoSignal

One backend platform (Fly.io, Docker) and one frontend platform (Vercel, static build).
Nothing here has been deployed yet; follow the steps in order and record the URLs you get.

## 0. Before you start

- Install `flyctl` and run `fly auth login`. Fly bills machine time; check current pricing on fly.io before
  deploying. `backend/fly.toml` sets `min_machines_running = 0` (no cost while idle, but a cold start on the
  first request). Set it to `1` to avoid cold starts when low first-request latency matters.
- A Vercel account connected to your GitHub repository.
- The artifact `backend/artifacts/<active_version>/planets.parquet` is stored with Git LFS. Run
  `git lfs pull` locally and check `ls -l backend/artifacts/*/planets.parquet` shows megabytes, not a
  ~130-byte pointer: `fly deploy` uploads your local files as the build context.

## 1. Backend on Fly.io

```bash
cd backend
# fly.toml says app = "exosignal-backend"; app names are global, so pick your own and edit fly.toml
fly apps create <your-backend-app>
fly deploy
curl -s https://<your-backend-app>.fly.dev/ready
```

The image needs only `PORT` (set), `CORS_ORIGINS` (step 3) and an artifact (baked into the image from
`backend/artifacts/active_version.txt`). Until step 3, no origin is allowed (`CORS_ORIGINS` defaults to `[]`), so a
browser on the deployed frontend cannot read API responses yet.

The build fails unless `backend/artifacts/active_version.txt` names a version directory that holds
`planets.parquet` and `ltr_model.joblib`: the Dockerfile runs the same check the app runs at startup (ADR 0009).

## 2. Frontend on Vercel

1. Vercel dashboard: Add New Project, import the GitHub repository. Keep the root directory as the
   repository root (`vercel.json` builds `frontend/` and serves `frontend/dist`).
2. Environment variable (Production): `VITE_API_URL = https://<your-backend-app>.fly.dev/api/v1`.
   The build fails on purpose if it is missing (see `frontend/vite.config.js`).
3. Deploy, and note the production URL, e.g. `https://<your-frontend>.vercel.app`.

## 3. Lock CORS to the frontend

```bash
cd backend
fly secrets set CORS_ORIGINS='["https://<your-frontend>.vercel.app"]'   # triggers a redeploy
```

Exact origins only: the API refuses to start on patterns like `https://*.vercel.app`, because Starlette
matches origins literally and such a pattern would silently block the real site.

## 4. Smoke test (must pass)

```bash
bash scripts/smoke_test.sh https://<your-backend-app>.fly.dev https://<your-frontend>.vercel.app
```

It checks every core endpoint returns 200, that the live `n_positives` equals the committed
`evaluation.json` of the active artifact, that the frontend serves `index.html`, and that CORS allows the
frontend origin. Then click through the site on a laptop and a phone.

## 5. Operating it

| task                   | command                                                                                                           |
| :--------------------- | :---------------------------------------------------------------------------------------------------------------- |
| logs                   | `cd backend && fly logs`                                                                                          |
| status / machines      | `fly status`                                                                                                      |
| list releases          | `fly releases`                                                                                                    |
| roll back the API      | `fly deploy --image <image-of-previous-release>` (find image refs with `fly releases`; see `fly releases --help`) |
| roll back the frontend | Vercel dashboard: Deployments, select a previous deployment, "Promote to Production"                              |
| ship a new model       | build a new artifact version, update `active_version.txt`, run the tests, `fly deploy` (takes effect on restart)  |

The API has no endpoint that changes the live model: a model goes live only through a reviewed commit and a
deploy (the API runs several worker processes, which load the active version at start).
`GET /api/v1/models/registry/active` reports both the version in `active_version.txt` and the version the
process serves (`served_version`, `serving_matches_pointer`).

**Promotion takes effect on restart.** The app reads the pointer once, at startup, and serves exactly that
version until it restarts; changing `active_version.txt` under a running process changes only what
`/models/registry/active` reports (`serving_matches_pointer: false`). If the pointer is missing, empty, names
a version that is not a plain directory name, names a missing directory, or the version lacks `planets.parquet`
or `ltr_model.joblib`, the app refuses to start and logs `Refusing to start: <reason> (artifacts directory: ...)`
at error level. Setting `ARTIFACT_VERSION` also refuses to start; the variable is no longer supported.

**Promoting or rolling back a model (docs/runbooks/model-promotion.md, ADR 0012).** Use
`python -m app.registry_cli` on a registry kept on a writable volume, never on the committed `backend/artifacts`
(the CLI refuses it, exit 2): seed the volume with the version directories, point the app at it with
`ARTIFACTS_DIR=/data/artifacts`, and run every command with `--registry-dir /data/artifacts` and
`--expected-active <the version you believe is active>`. The change takes effect when the app restarts. The
current `docker-compose.yml` mounts the committed directory read-only (`./backend/artifacts:/app/artifacts:ro`),
so a compose deployment supports no promotion; its model changes only through a commit and a rebuild.
`/metrics` reports `model_promotion_history_valid` (1 if the promotion history verified at startup) and
`model_active_version_info`; a 0 is an alert (runbook, "History is broken").

**The model must match its recorded SHA-256.** At startup the app hashes `ltr_model.joblib` and compares it with
`artifacts.model.sha256` in the version's `registry_entry.json` before loading it (docs/adr/0010). If that file
is missing, records no hash or a malformed one, or the model's bytes differ, the app refuses to start with
`Refusing to start: ...` as above, for example `ltr_model.joblib failed its integrity check: expected SHA-256
<12 characters>…, got <12 characters>…`. Rebuild and register the version with the pipeline, or redeploy the
committed artifacts; never edit the recorded hash by hand to make it start.

**The catalog must match its declared schema.** At startup the app checks `planets.parquet` against
`backend/app/catalog_schema.py` (docs/adr/0011): every declared column present with its type, no undeclared
column, `planet_name` filled and unique, and the duplicate columns (such as `priority_score` and
`ml_priority_score`) equal. If not, it refuses to start with `Refusing to start: ...`, for example
`Artifact <version> lacks required columns ['kempton_size_class']: rebuild it`. An older artifact is no longer
served through fallbacks: rebuild it with the pipeline.

**What Fly does when a release fails to start.** `fly.toml` sets one HTTP check, `GET /ready` (grace period 15 s,
interval 30 s, timeout 5 s), and no `release_command` or `strategy`, so Fly uses its default rolling deploy.
With `uvicorn --workers 2`, a refusal does not stop the container: the supervisor keeps restarting the workers
(about every 8 s on a local run, each logging the refusal) and nothing listens on the port, so the check fails
with a refused connection, not a 503. Per Fly's documentation a rolling deploy does not replace a healthy machine
with one that fails its checks, so the old release should keep serving; nothing has been deployed yet, so this is
unverified. After a failed deploy, read `fly logs` for `Refusing to start` and check `fly status`.

## Configuration reference

| variable                | where         | value                                                                                                         |
| :---------------------- | :------------ | :------------------------------------------------------------------------------------------------------------ |
| `CORS_ORIGINS`          | Fly secret    | `["https://<your-frontend>.vercel.app"]`                                                                      |
| `TRUSTED_PROXY_HOPS`    | `fly.toml`    | `1` (Fly's proxy appends the client IP to `X-Forwarded-For`)                                                  |
| `RATE_LIMIT_PER_MINUTE` | `fly.toml`    | `120` per client per machine (N machines allow N x)                                                           |
| `RATE_LIMIT_STORE`      | unset         | `sqlite` (default): the machine's workers share one count                                                     |
| `REDIS_URL`             | secret, unset | only for `RATE_LIMIT_STORE=redis`: one count for all machines ([ADR 0016](docs/adr/0016-redis-rate-limit.md)) |
| `MACHINE_ID`            | unset         | with several machines: a different name on each, returned as the header `X-Machine-ID`                        |
| `VITE_API_URL`          | Vercel env    | `https://<your-backend-app>.fly.dev/api/v1`                                                                   |

Rate limiting needs a writable temp directory (or `RATE_LIMIT_STORE_PATH` on a local disk). Failures, alarms and
rollback: [docs/runbooks/rate-limiting.md](docs/runbooks/rate-limiting.md).

`ENABLE_BENCHMARK_ENDPOINT` is off by default and should stay unset on Fly: `GET /api/v1/system/latency-benchmark`
then returns 404 and is absent from the OpenAPI schema (the endpoint lets any caller run up to 500 queries). Set it
to `true` only for local development. While it is off, the Registry page shows "not available" in place of the
timing panel.

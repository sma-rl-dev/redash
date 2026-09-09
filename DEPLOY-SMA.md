# Redash - Deployment, Seed, and Smoke Notes

## Quick Start

```bash
./tester-env deploy    # Build editable source, start services, create deterministic admin
./tester-env seed      # Populate with deterministic seed data
./tester-env verify    # Check seeded state
./tester-env reset     # Clean slate (containers + volumes; image kept)
```

## CLI Commands

| Command  | Description |
|----------|-------------|
| `deploy` | Build server/scheduler/worker from editable source, start postgres+redis, create tables, create deterministic admin |
| `seed`   | Load fixture table + seed via REST API as admin |
| `verify` | Check login page, form login, and seeded state (data source, 2 queries, dashboard, 9 monthly rows) |
| `reset`  | `compose down -v`: removes only this run's containers and volumes (image kept) |
| `stop`   | Stop containers (data kept) |
| `status` | Show container status |
| `logs`   | Follow container logs |

Options: `--run-id <id>` scopes container/project/subnet names for parallel runs; `--port <port>` overrides host port. `IMAGE_TAG` env overrides the image name (content-addressed by `scripts/rl-env`); `RUN_ID` never enters the image name.

## Build

`docker-compose.tester-env.yml` builds `server`, `scheduler`, `worker` from the root `Dockerfile` (editable source) with `skip_frontend_build: ""` (empty string forces the full yarn frontend build; upstream dev compose defaults to `skip_frontend_build=true`, which ships an empty index.html). Postgres (`postgres:18-alpine`) and redis (`redis:7-alpine`) are pinned dependency images.

First build is slow (~10+ min: yarn frontend build + pip backend build; image ~2.13 GB). Subsequent deploys reuse the cached image.

```bash
./tester-env deploy
```

Parallel-run example:

```bash
PORT=5011 ./tester-env --run-id run-001 deploy
./tester-env --run-id run-001 seed
./tester-env --run-id run-001 verify
./tester-env --run-id run-001 reset
```

## Deploy Details

- Port: `5001` (override with `PORT` env or `--port`)
- URL: `http://localhost:5001/`
- Tables created via `compose run --rm server create_db` (retried up to 30x until postgres is ready)
- Admin created via `/app/manage.py` inside the server container:
  `manage.py users create_root <email> <name> --password <pw> --org default`, then `manage.py users password <email> <pw>` (idempotent re-run path)
- Deterministic secrets pinned in the overlay: `REDASH_COOKIE_SECRET`, `REDASH_SECRET_KEY`
- Rate limiting disabled (`REDASH_RATELIMIT_ENABLED=false`)
- Each run gets a deterministic `/24` subnet derived from `RUN_ID` (default run: `10.201.0.0/24`; override with `SUBNET` env) because default Docker pools on the build host are exhausted
- Services: server (`command: server`), scheduler, worker; scheduler/worker wait on server

## Credentials

- Email: `admin@example.com`
- Password: `adminadmin123`
- Override with `REDASH_ADMIN_EMAIL` / `REDASH_ADMIN_NAME` / `REDASH_ADMIN_PASSWORD`

## Seed Data

```bash
./tester-env seed
```

1. `seed_fixtures/sales.sql` loaded into compose postgres via psql: creates `seed_sales` (18 fixed rows: 3 regions x 2 channels x 3 months, Q1 2026) and ensures the `redash` libpq role exists.
2. `seed_fixtures/seed.py` drives the REST API (form login as admin, CSRF token from `/login`):
   - Data source `Sales Warehouse` (type `pg`, host `postgres:5432`, trust auth)
   - Query `Monthly Revenue by Region` (published; grouped monthly totals -> 9 rows)
   - Query `Orders Missing Region (edge case)` (published; 0 rows by design)
   - Visualization `Revenue Chart` (CHART on the monthly query)
   - Dashboard `Q1 Sales Overview` (published; chart + table widgets)
3. Seed is idempotent after reset (fresh DB: same names) and safe to re-run without reset (objects found by name, updated in place, never duplicated).

## Verify

```bash
./tester-env verify
```

- `/login` serves the Redash page
- Form POST to `/login` (email + password + csrf_token) returns 302 (note: `/api/session` does NOT accept this login; the HTML form endpoint is the supported path)
- `Sales Warehouse` data source, both queries, and `Q1 Sales Overview` dashboard present via API
- `Monthly Revenue by Region` latest result has exactly 9 rows

## Reset

```bash
./tester-env reset
```

Removes only this run's containers and named volumes. Never touches `alevern/chromium-browser` or running `chromium-ls*` browser containers; never runs broad `docker prune`.

## Browser Verification

Login at `/login` as `admin@example.com / adminadmin123`; Queries list shows `Monthly Revenue by Region` and `Orders Missing Region (edge case)`; the monthly query view shows a 9-row table plus the Revenue Chart; the `Q1 Sales Overview` dashboard shows 2 widgets; refresh/execute produces a visible state change.

## Known Risks / Gotchas

- Upstream `compose.yaml` includes a `maildev` service; the tester-env overlay omits it (pinned `REDASH_MAIL_DEFAULT_SENDER` only; no mail flows in seed/verify).
- Admin management runs at `/app/manage.py` inside the container (WORKDIR is `/app` in the image); `manage.py` at repo root maps to the same file.
- Login is form POST to `/login` with `email`, `password`, `csrf_token` fields (expect 302), not POST to `/api/session`.
- The pg query runner connects as OS user `redash` via libpq defaults; `sales.sql` creates that role after a volume-wiping reset.
- Default Docker subnet pools on the build host are exhausted, so the overlay requires an explicit `SUBNET`; the CLI derives one deterministically from `RUN_ID`.
- `REDASH_ENFORCE_CSRF=true` is kept; the seed script reads the CSRF token from the login page HTML.
- Pin postgres `fsync=off / full_page_writes=off / synchronous_commit=OFF` in the overlay for faster local runs (not for production).

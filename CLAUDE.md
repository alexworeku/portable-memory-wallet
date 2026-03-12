# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Running the app

```bash
# Install (editable)
pip install -e .

# Start the server (default port 8090)
python -m backend --port 8090

# Custom host/port
python -m backend --host 0.0.0.0 --port 8080
```

The server serves both the REST API and the frontend static files from a single process. Open `http://127.0.0.1:8090` after starting.

## Environment

Copy `.env.example` to `.env` before first run. Key variables:

| Variable                  | Default                                | Purpose                                   |
| ------------------------- | -------------------------------------- | ----------------------------------------- |
| `LEARNER_ID`              | `asu_demo_user_001`                    | Identifies the learner's memory namespace |
| `PMW_OWNER_USER_ID`       | `demo.learner`                         | Owner ID stored in grant records          |
| `PMW_POSTGRES_DSN`        | `postgresql://localhost:5432/postgres` | PostgreSQL connection string              |
| `DEMO_AUTH_GRANT_DB_PATH` | `./demo_integration_grants.json`       | Persisted connected-app grants            |

## Architecture

```
backend/    ← Python package, started with: python -m backend
frontend/   ← Static HTML/CSS/JS, served by backend/server.py
```

### Request flow

```
Browser → backend/server.py (SimpleHTTPRequestHandler)
              ├── /api/wallet/*  → backend/wallet.py (PMWWalletService)
              │       ├── storage: backend/postgres_store.py (PMWPostgresStore)
              │       ├── authz:   backend/cedar_auth.py (CedarAuthorizer)
              │       └── grants:  backend/grant_store.py (IntegrationGrantStore)
              └── /*             → frontend/ static files
```

### Storage backend

`PMWWalletService` uses `PMWPostgresStore` exclusively — there is no filesystem fallback. `backend/runtime.py` wires everything together from env vars, runs `ensure_schema()` on startup, and seeds the six default buckets for a new learner.

### Authorization

Every bucket operation goes through `CedarAuthorizer.is_allowed(principal, action, bucket)`. The principal is always `"learner"` for UI interactions. Default policies permit learners full CRUD on all buckets. Connected apps carry their own Cedar permission map (per-bucket, per-action toggles) stored in `demo_integration_grants.json`.

### Connected apps

Apps are stored as `IntegrationGrantRecord` objects in `IntegrationGrantStore` (a JSON file). Each record holds `app_access_profile` (read/write per bucket) and `cedar_permissions` (four actions per bucket). The wallet's `_connected_app_view()` merges these into the shape the frontend expects.

### Frontend SPA

`frontend/app.js` is a vanilla JS SPA with three views managed by `switchView(view, payload)`:

- `"all"` — paginated memory log across all buckets
- `"bucket"` — memory log filtered to one bucket
- `"app"` — connected app detail with memories + Cedar permission toggles

State is held in a plain `state` object. All API calls go through the `api(path, opts)` helper which throws on non-2xx responses.

# ImpactLedger

**A nonprofit fund transparency prototype for project allocations, expenditure tracking, double-entry journal records, and financial audit trails.**

ImpactLedger is a full-stack application designed to demonstrate how financial activity associated with nonprofit projects can be recorded, validated, and inspected through a REST API and a web dashboard.

## Overview

Nonprofit organizations need clear records of how funds are allocated and spent. ImpactLedger explores a software-based approach to making project-level financial activity easier to inspect.

The application combines a FastAPI backend with a React and TypeScript dashboard. Its backend provides endpoints for managing organizations, projects, accounts, journal entries, allocations, expenditures, transparency summaries, and audit logs.

> **Project status:** Prototype. This project is intended for learning and demonstration, not for managing real funds or production financial records.

## Features

- **Organization and project management:** Create organizations and manage project records.
- **Account management:** Create and list financial accounts.
- **Journal entries:** Validate that journal entry debits and credits balance.
- **Fund allocation:** Record allocations from accounts to projects.
- **Expenditure tracking:** Record project expenditures against configured accounts.
- **Transparency reporting:** Retrieve project budgets, allocated funds, spending, and remaining balances.
- **Audit logging:** Inspect recorded financial actions.
- **Web dashboard:** View project-level financial summaries through a React interface.
- **API documentation:** Explore request schemas and endpoints using Swagger UI.
- **Automated tests:** Test key API workflows and financial validation rules.

## Dashboard Preview
![ImpactLedger dashboard](screenshorts/dashboard.png)

## Technology Stack

| Component | Technology |
|---|---|
| Backend | Python, FastAPI |
| ASGI server | Uvicorn |
| Data models and persistence | SQLAlchemy |
| Request validation | Pydantic |
| Database | SQLite for local development and PostgreSQL for production |
| Frontend | React, TypeScript |
| Frontend tooling | Vite |
| API documentation | OpenAPI / Swagger UI |
| Testing | pytest |

## Project Structure

```text
impactledger/
├── backend/
│   ├── app/
│   │   ├── __init__.py
│   │   ├── database.py
│   │   ├── main.py
│   │   └── models.py
│   ├── tests/
│   │   └── test_api.py
│   └── requirements.txt
├── frontend/
│   ├── src/
│   │   ├── App.tsx
│   │   ├── api.ts
│   │   ├── auth.tsx
│   │   ├── roles.ts
│   │   ├── tokenStore.ts
│   │   ├── main.tsx
│   │   └── styles.css
│   ├── package.json
│   ├── package-lock.json
│   ├── vitest.config.ts
│   └── vite.config.ts
├── .gitignore
└── README.md
```

## Getting Started

### Prerequisites

- Python 3.10 or later, compatible with the dependencies in `backend/requirements.txt`
- Node.js and npm
- Git

### 1. Clone the repository

```bash
git clone https://github.com/AtharvaAwasthy/impactledger.git
cd impactledger
```

### 2. Set up the backend

From the project root:

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
export APP_ENV=development
export JWT_SECRET_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(48))')"
```

The local database defaults to `sqlite:///./impactledger.db`. Start the API in development mode:

```bash
uvicorn app.main:app --reload
```

The API should be available at `http://127.0.0.1:8000`.

### 3. Explore the API

Open Swagger UI in your browser:

`http://127.0.0.1:8000/docs`

Check the health endpoint:

```http
GET /health
```

Expected response:

```json
{
  "status": "ok"
}
```

### 4. Start the frontend

Open a second terminal at the project root. Install the locked dependencies and create a local frontend configuration:

```bash
cd frontend
cp .env.example .env.local
npm ci
npm run dev
```

Open the local URL printed by Vite, typically `http://localhost:5173`.

The backend must be running for the frontend to load authenticated organization data. `VITE_API_BASE_URL` is a public API origin compiled into the browser bundle; it must never contain a JWT secret or other private credential.

### Frontend authentication and local development

The frontend calls `POST /auth/register` or `POST /auth/login`, keeps the returned access token in `sessionStorage`, then calls `GET /auth/me` to establish the authenticated user state. Protected calls are sent through one typed API client, which adds the bearer token and maps API failures to user-facing messages. A `401` clears the token and returns the user to sign in. Sign out clears the in-memory token and the current tab's session storage.

`sessionStorage` keeps a session across reloads in one tab and is cleared when that tab's session ends. It is still readable by JavaScript on the page, so an XSS vulnerability could steal the token. The current API uses bearer tokens; an HttpOnly cookie session would reduce JavaScript access but needs a matching backend cookie and CSRF design. The frontend does not log tokens, and React renders server data as text rather than injecting HTML. The browser bundle contains no JWT signing secret. Logout clears the browser's token; the stateless backend does not revoke a copied token, which remains usable until its 30-minute expiry.

After registration, the user is signed in and prompted to create an organization. The backend assigns that user the `owner` role, and the organization selector uses memberships returned by the API. The selected organization ID is sent as a request filter; the backend verifies membership and remains the authorization authority. The role-aware controls only improve the interface and do not replace backend RBAC.

Set `VITE_API_BASE_URL` in `frontend/.env.local` for local work, or in the frontend build environment for deployment. Vite exposes `VITE_` values to browser code, so only public configuration belongs there. The backend's `CORS_ALLOWED_ORIGINS` must include the exact frontend origin (the development default is `http://localhost:5173`). CORS is a browser policy, not an authentication control. For example, when serving Vite from a different host or port, set that exact origin in the backend environment.

Run the frontend checks from `frontend/`:

```bash
npm run typecheck
npm test
npm run build
```

### 5. Run the backend tests

In a terminal:

```bash
cd backend
source .venv/bin/activate
python -m pytest -m "not postgresql" -v
```

This runs the SQLite unit and regression suite. PostgreSQL integration tests use the separate command below.

## PostgreSQL

The M8 migrations and integration suite were verified on PostgreSQL 17.11. The schema uses standard PostgreSQL transactions, foreign keys (including composite tenant keys), check and unique constraints, and row-level `SELECT ... FOR UPDATE` locks. Earlier PostgreSQL majors were not exercised in this run. Install the backend dependencies to get the psycopg 3 driver; do not put database credentials in source files.

Set `DATABASE_URL` in the backend process environment, for example:

```bash
export DATABASE_URL='postgresql+psycopg://impactledger@localhost:5432/impactledger'
```

The URL may also use `postgresql://`; the backend normalizes it to the psycopg 3 dialect. Keep the database URL in a secret store or an untracked local environment file when it contains credentials.

From `backend/`, inspect and apply migrations with:

```bash
alembic current
alembic upgrade head
alembic current
alembic check
```

The application does not create or migrate tables at startup. Apply migrations as a separate deployment step before starting API instances.

The SQLite unit suite remains independent of `DATABASE_URL`:

```bash
python -m pytest -m "not postgresql" -v
```

Run PostgreSQL integration tests against a disposable PostgreSQL database whose role can create and drop schemas. Prefer a dedicated test URL so the integration suite cannot accidentally target the production database:

```bash
export POSTGRES_TEST_DATABASE_URL='postgresql+psycopg://impactledger_test@localhost:5432/impactledger_test'
python -m pytest -m postgresql -v
```

The suite also accepts `DATABASE_URL` as a fallback when `POSTGRES_TEST_DATABASE_URL` is unset. It creates a unique temporary schema, runs `alembic current`, upgrades that schema to `head`, checks the reflected schema against SQLAlchemy metadata, and drops the schema afterward. The test role therefore needs `CREATE` and `DROP` schema privileges. PostgreSQL integration tests cover tenant constraints, accounting validation, transaction rollback, idempotency, and row-lock concurrency. SQLite locking behavior is not treated as proof of PostgreSQL concurrency behavior.

Financial transactions assume PostgreSQL's default `READ COMMITTED` isolation. Allocation and expenditure requests lock the project row before account rows; journal posting locks referenced project rows and then account rows, each in ascending ID order. Keep that lock order if adding financial write paths, and rerun the integration suite if transaction isolation changes. `DateTime(timezone=True)` values are stored as `timestamptz`; PostgreSQL returns them as aware datetimes in the session's configured time zone, while preserving the instant.

## Production Deployment

Production requires PostgreSQL and the following environment variables. Inject secrets through the hosting provider's secret store.

| Variable | Purpose |
|---|---|
| `APP_ENV=production` | Enables production configuration checks |
| `DATABASE_URL` | PostgreSQL URL using `postgresql+psycopg://` (plain `postgresql://` is also normalized) |
| `JWT_SECRET_KEY` | Random secret of at least 32 bytes; never reuse a local or test key |
| `CORS_ALLOWED_ORIGINS` | Comma-separated HTTPS frontend origins; omit only for a non-browser API |
| `PORT` | Optional container listen port; defaults to `8000` |

In production, a missing database URL, a SQLite URL, a missing/short JWT key, a wildcard CORS origin, or an HTTP CORS origin prevents the API from starting. CORS defaults to the Vite localhost origin only in development and to no cross-origin browser origins in test/production. CORS is not an authentication control.

Create a PostgreSQL database using your database provider's process and keep TLS enabled for remote connections. Prefer a migration role with schema DDL privileges and a separate runtime role limited to the application's data access. From `backend/`, point `DATABASE_URL` at the migration role while applying and verifying the schema:

```bash
alembic upgrade head
alembic current
alembic check
```

The `backend/Dockerfile` builds a non-root API image with no secrets. Build it from the repository root, then run the one-shot migration command with the migration role's environment and the same image:

```bash
docker build -t impactledger-api -f backend/Dockerfile backend
docker run --rm --env-file /path/to/migration.env impactledger-api alembic upgrade head
docker run --rm -p 8000:8000 --env-file /path/to/runtime.env impactledger-api
```

The runtime environment file must be outside version control. The container starts Uvicorn without `--reload` and does not run migrations automatically. `/health` is a lightweight liveness route; `/ready` checks the database and returns only a generic status. The container does not trust forwarded proxy headers by default. If deployment needs them, configure Uvicorn to trust only the exact ingress proxy addresses.

The SQLAlchemy engine uses `pool_pre_ping` and keeps SQLAlchemy's default pool sizing and checkout timeout rather than imposing a deployment-wide connection budget. Set PostgreSQL driver options such as `connect_timeout` in `DATABASE_URL` when appropriate, and size the aggregate pool across all API workers against the database's connection limit.

For a non-container deployment, install `backend/requirements.txt` and run `alembic upgrade head` before `uvicorn app.main:app --host 0.0.0.0 --port 8000`. Do not use `--reload` in production. Build the frontend with `npm ci && npm run build` from `frontend/`, setting `VITE_API_BASE_URL` to the deployed API origin at build time. Configure the backend's HTTPS `CORS_ALLOWED_ORIGINS` to include the deployed frontend origin.

After migrations and startup, run the live API smoke check against a dedicated deployment or test tenant:

```bash
cd backend
SMOKE_TEST_API_URL=https://api.example.com python scripts/smoke_test.py
```

It checks liveness and database readiness, registers and logs in, creates an organization, verifies cross-tenant denial with a second user, and posts synthetic journal, allocation, and expenditure records. It leaves those test records in the database. Confirm migrations are at head with `alembic current` and check for model drift with `alembic check` before the smoke test.

GitHub Actions runs the full SQLite and PostgreSQL pytest suites and applies/checks migrations against an ephemeral PostgreSQL 17 service. Local SQLite tests and the production API do not need PostgreSQL test credentials. Run the full backend suite with `python -m pytest -q` after installing `requirements-dev.txt`.

### Backups and recovery

Database transaction rollback protects a single failed operation; it is not a backup or disaster-recovery plan. For managed PostgreSQL, enable encrypted automated snapshots and point-in-time recovery with retention appropriate to the service. For self-managed PostgreSQL, schedule encrypted base backups and archive WAL continuously to a separate failure domain. Restrict and audit backup access, retain copies outside the database host/account, and regularly restore into an isolated environment to verify recovery objectives. ImpactLedger does not implement or operate backups.

## API Endpoints

The following endpoints cover the main application workflows. Use Swagger UI to inspect their request and response schemas.

| Method | Endpoint | Purpose |
|---|---|---|
| GET | `/health` | Check API availability |
| GET | `/ready` | Check database readiness |
| POST | `/auth/register` | Register an account and return an access token |
| POST | `/auth/login` | Authenticate and return an access token |
| GET | `/auth/me` | Return the authenticated user's profile |
| POST | `/organizations` | Create an organization |
| GET | `/organizations` | List the authenticated user's organizations and roles |
| GET | `/projects` | List projects |
| POST | `/projects` | Create a project |
| GET | `/accounts` | List accounts |
| POST | `/accounts` | Create an account |
| GET | `/journal-entries` | List journal entries |
| POST | `/journal-entries` | Post a journal entry |
| GET | `/allocations` | List organization allocations |
| POST | `/allocations` | Allocate funds to a project |
| GET | `/expenditures` | List project expenditures |
| POST | `/expenditures` | Record a project expenditure |
| GET | `/transparency/projects` | Retrieve project financial summaries |
| GET | `/audit-logs` | Inspect audit events |

## Financial Integrity

The prototype includes validation for key financial workflows:

- Journal entries must have equal, positive total debits and credits.
- Expenditures must reference appropriately configured accounts.
- Allocation and expenditure workflows update project-level financial summaries.
- Financial actions generate audit events that can be inspected through the API.

Amounts are represented using integer fields such as `amount_minor`, `debit_minor`, and `credit_minor`, avoiding floating-point arithmetic for stored monetary amounts.

**Currency convention:** Confirm the currency and minor-unit interpretation in the implementation before using reported values in a real financial context.

These controls demonstrate selected validation rules; they do not constitute a complete accounting compliance or financial security system.

## Current Limitations

ImpactLedger is an early-stage prototype. Before production use, it would require additional work, including:

- Deployment-specific review of PostgreSQL migration and concurrency behavior
- Operational backup, recovery, monitoring, rate-limiting, and incident-response procedures
- Tamper-resistant audit-log retention and independent accounting review
- Browser storage remains exposed to same-origin JavaScript; a cookie-based session would need backend support and CSRF protections
- Independent verification of accounting rules and reporting calculations

The default local development and unit test setup uses SQLite. PostgreSQL integration tests must run against the target PostgreSQL major version before production deployment. The local database file is excluded from version control.

## Future Improvements

Potential next steps include richer financial reporting, exportable transparency reports, and team membership administration.

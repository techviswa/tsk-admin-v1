# Taskoora AdminCore

The platform control panel for Taskoora. Platform staff use it to manage businesses, outlets, users, plans,
subscriptions and modules, and to see read-only copies of each business's POS data. The POS itself is a
separate repository (`techviswa/pos_v1`); the two talk through an authenticated HTTP bridge.

| Part | Technology | Hosted on |
| --- | --- | --- |
**New here? Start with [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)** — the system map: what each part does,
how AdminCore and the POS talk, and where to change what.

| API (`backend/`) | Python 3.14, FastAPI, MongoDB (Motor) | Render, service `tsk-admin-v1` |
| Web console (`frontend/`) | React 19 (Create React App + craco), Tailwind, shadcn/ui | Vercel; `/api` is forwarded to Render |

## Run locally

Requirements: Python 3.14, Node 20, a local MongoDB.

```powershell
copy .env.development.example .env.development.local   # then fill in local values
npm install
npm run dev            # API on http://127.0.0.1:8000, console on http://localhost:3001
```

`docs/local-and-production.md` explains local and production data, the POS bridge and the release checks.

## Test

```powershell
cd backend
.venv\Scripts\python.exe -m pip install -r requirements-test.txt
.venv\Scripts\python.exe -m unittest discover -s . -p "test_*.py"
# Optional real-database checks against a local MongoDB (they create and drop their own databases):
$env:RUN_PROJECTION_DB_TESTS="1"; .venv\Scripts\python.exe -m unittest discover -s . -p "test_*.py"

cd ..\frontend
npm test -- --watchAll=false
npm run build
```

GitHub Actions runs all of these on every push and pull request (`.github/workflows/ci.yml`).

## Deploy

Pushing to `master` deploys both parts automatically (Render for the API, Vercel for the console).

- Python is pinned by `backend/.python-version`; runtime packages are pinned in `backend/requirements.txt`.
  Change versions deliberately, run the tests, then deploy.
- Production settings are validated at start-up (`backend/production_config.py`). Missing or weak required
  settings stop the API from starting; advisable settings are logged as "Production configuration advice".
- Health: `GET /api/health` (process up), `GET /api/ready` (configuration and database ready),
  `GET /api/operations/health` (signed-in platform staff: job queues, POS bridge, database indexes).

### Production settings

Required: `MONGO_URL`, `DB_NAME`, `JWT_SECRET` (32+ characters), `FRONTEND_URL`, `POS_CORE_API_BASE_URL`,
`POS_CORE_API_KEY` (32+ characters, identical to the POS service's `ADMINCORE_API_KEY`).

Recommended: `MFA_ENCRYPTION_KEY` (protects two-factor and integration secrets independently of
`JWT_SECRET`), `REQUIRE_PLATFORM_MFA=true`, `SENTRY_DSN`.

First start only: `ADMIN_EMAIL` and `ADMIN_PASSWORD` (12+ characters) create the first platform administrator.
They are ignored once that account exists.

Never commit real values. `.env.production.example` lists the names with placeholders.

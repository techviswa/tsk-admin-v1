# Taskoora AdminCore — system map

Read this first. It explains what each part does, how AdminCore and the POS talk, and where to make a change.
Setup and deployment steps are in the main [README](../README.md); local vs production data in
[local-and-production.md](local-and-production.md).

## 1. The big picture

```
 Taskoora staff / business owners                    Cashiers, waiters, kitchen
            │ browser                                         │ browser / tablet
            ▼                                                 ▼
 ┌──────────────────────────┐                     ┌──────────────────────────┐
 │ AdminCore console (React)│                     │ POS app                  │
 │ Vercel                   │                     │ separate repo: pos_v1    │
 └────────────┬─────────────┘                     └────────────┬─────────────┘
              │ /api/* (forwarded by vercel.json)              │
              ▼                                                ▼
 ┌──────────────────────────┐   POS bridge (HTTPS + key)  ┌──────────────────────────┐
 │ AdminCore API (FastAPI)  │ ──────────────────────────► │ POS API (Node)           │
 │ Render (AWS later)       │ ◄────────────────────────── │ Render (AWS later)       │
 └────────────┬─────────────┘                             └────────────┬─────────────┘
              ▼                                                        ▼
       MongoDB Atlas                                              PostgreSQL
       db: taskoora_admincore                                     (the POS's own data)
```

**Who owns what**

| Owned by AdminCore (the truth lives here) | Owned by the POS (AdminCore keeps a read-only copy) |
| --- | --- |
| Businesses, owners, platform staff, roles | Bills, orders, payments, KOTs |
| Plans, prices, subscriptions, add-ons | Menu items, stock, recipes, suppliers |
| Which features and limits each business gets | Tables, shifts, staff schedules, customers |
| Audit log of every admin action | Reports, QR scans, printer jobs, etc. |

Rule of thumb: AdminCore **decides** (who may use what, on which plan); the POS **runs the restaurant** and
reports back. AdminCore never edits sales data in the POS.

## 2. How the two systems talk

All traffic is server-to-server over HTTPS with a shared secret key (`POS_CORE_API_KEY` here, `ADMINCORE_API_KEY`
on the POS — the same value). The exact promises each side makes are in
[pos-phase1-contract.md](pos-phase1-contract.md).

**AdminCore → POS (pushes)**

| What | When | Code |
| --- | --- | --- |
| Create the POS business, outlet and owner login | "Add a restaurant" | `pos_provisioning_worker` in `server.py` |
| Plan, features and limits ("entitlements") | Any plan / add-on / override change; re-checked every 30 s | `pos_entitlements.py`, `reconcile_pos_entitlements` |
| Subscription status (active, past due, suspended…) | Status change, expiry | `subscription_lifecycle.py`, `push_subscription_status_to_pos` |
| Feature switches per outlet | Business control screen | `PUT /businesses/{id}/pos-features` |
| Profile, password, product and outlet edits | Admin edits | `pos_profile_updates.py`, `pos_product_commands.py`, outlet commands |
| Privacy erasure requests | On request | `pos_privacy.py` |

**POS → AdminCore (data copies)**

AdminCore pulls each "area" (bills, stock, staff…) from `GET sync/export/<area>` on the POS and stores a
read-only copy in a `pos_*` collection. This happens:

1. when the POS notifies AdminCore of a change (`POST /api/pos-bridge/sync/{resource}` with the key),
2. when staff press Refresh / "Refresh everything" in the console,
3. automatically every 10 minutes as a safety net (`pos_reconciliation.py`).

Every request becomes a job in `pos_change_jobs`; `pos_sync_worker.py` works through them, retries failures,
and re-tries long-failed jobs after a cool-down. The list of areas and their table columns is in
`pos_operations.py` (backend) and `frontend/src/lib/posOperations.js` (screen).

If the POS does not offer an area (it isn't in its `capabilities.exports` list), AdminCore marks it
"not provided" instead of failing.

## 3. Folder map

```
backend/                 AdminCore API (Python)
  server.py              Entry point (`uvicorn server:app`): builds the app, mounts every router, starts the
                         background workers; still holds the POS-linked areas (see section 4)
  core/                  Shared foundations (no routes here)
    config.py            Settings from the environment (.env locally, Render dashboard in production)
    database.py          The MongoDB connection
    security.py          Passwords, tokens, cookies, the signed-in user, access checks
    audit.py             The activity log
    catalog.py           What Taskoora sells: modules, plan feature lists, default plans, add-ons
    entitlements.py      Which features/limits a business has (plan + add-ons + overrides)
    pos_read_scope.py    Which POS records a signed-in user may read
    models.py            Request/response shapes
    naming.py            Short codes and URL-friendly names
  routes/                One file per area of the API (each mounted under /api)
    auth.py              Sign in/out, refresh, two-step login       /api/auth
    clients.py           Owner contacts                              /api/clients
    dashboard.py         Home page: stats, sales trend, attention    /api/dashboard
    plans.py             Plans and prices                            /api/plans
    qr_codes.py, modules.py, settings.py, feature_flags.py, audit_logs.py, integrations.py, control_center.py
  pos_*.py               POS bridge helpers: sync worker, reconciliation, entitlements, exports, commands
  platform_rbac.py       Who on the Taskoora team may do what (roles and permissions)
  auth_guard.py, mfa.py  Sign-in protection and two-step login
  saas_billing.py        Razorpay payments for subscriptions
  subscription_lifecycle.py  Trials ending, payment overdue, suspension
  production_config.py   Refuses to start in production with missing/weak settings
  report_pdf.py          PDF report exports
  test_*.py              Automatic tests (one file per area); testing_support.py = shared test helpers
frontend/src/            AdminCore console (React)
  App.js                 Page routes
  pages/                 One file per screen
  components/layout/     Sidebar, top bar, search (Ctrl+K), shortcuts
  components/pos-admin/  Pieces of the POS records screen (summary, filters, table, side panel)
  components/ui/         Shared building blocks (buttons, tables, dialogs) — shadcn/ui
  hooks/                 Reusable data loaders (e.g. usePosAdminReport)
  lib/posAdminRecords.js POS record areas: titles, columns, record <-> form conversion
  lib/navigation.js      The sidebar menu: every page and its group
  lib/posOperations.js   POS areas: columns, help text, status badges
  lib/wording.js         Plain-language labels for statuses and activity
  lib/api.js             The single place that talks to the API
  contexts/AuthContext.js  Who is signed in
docs/                    This map, the POS contract, local/production guide; history/ = old reports
scripts/                 Dev launcher and one-off data-recovery tools
tests/                   Cross-project checks (AdminCore + POS together), run by CI
.github/workflows/ci.yml Runs every test and build on each push
```

## 4. Inside `server.py`

After the first split (December 2026) `server.py` is about 5,400 lines. It still holds the areas that are tightly
linked to the POS, in labelled sections (search for the `====` banners):

| Section | Route prefix | What it does |
| --- | --- | --- |
| POS request plumbing | (none) | Talking to the POS: rate limits, retries, provisioning new businesses |
| Business, outlet, product routes | `/api/businesses`, `/api/outlets`, `/api/products` | Restaurants, branches, menu items (pushed to the POS) |
| User routes | `/api/users` | Team members and owner logins (pushed to the POS) |
| Subscription and billing routes | `/api/subscriptions`, `/api/billing` | Plan changes, previews, Razorpay; pushes plans to the POS |
| POS admin operations | `/api/pos-admin` | Read-only POS data screens (sales, stock, staff…) |
| POS project bridge | `/api/pos-bridge` | Sync jobs, imports, POS notifications (largest section) |
| Register routers, seed data, startup | (none) | Mounts every router, default plans/modules, indexes, background workers |
| Request hygiene, CORS | (none) | Forgery (CSRF) check, request size limit, security headers, allowed websites |

**Import rules:** `core/` never imports from `routes/` or `server.py`; `routes/` imports only from `core/` and the
helper modules; `server.py` imports from both. Imports only go one way, so there are no cycles.

**Tests:** use `patch_shared("db", fake)` from `testing_support.py` instead of `patch.object(server, "db", fake)`.
It swaps the name in `server.py` and in every split module that shares it, so one fake replaces it everywhere.

## 5. Background workers

Started at boot (the `STARTUP` section of `server.py`). All are safe to restart; work is stored as jobs in MongoDB.

| Worker | Every | Job |
| --- | --- | --- |
| POS provisioning | continuous | Creates new businesses in the POS |
| POS sync worker | continuous | Imports POS areas (`pos_change_jobs`) |
| POS privacy worker | continuous | Runs erasure requests |
| Reconciler | 10 min | Queues a fresh copy of every area as a safety net |
| Entitlement reconciliation | 30 s | Makes sure the POS has each business's current plan |
| Profile / product / outlet command workers | continuous | Sends admin edits to the POS, with recovery |
| Subscription expiry | periodic | Ends trials, marks overdue, suspends |
| Maintenance | periodic | Housekeeping |

## 6. Main database collections (MongoDB)

| Group | Collections |
| --- | --- |
| Accounts | `users`, `user_mfa`, `clients` |
| Businesses | `businesses`, `outlets`, `business_modules`, `modules`, `settings`, `feature_flags` |
| Plans & money | `plans`, `plan_entitlements`, `plan_limits`, `features`, `subscriptions`, `subscription_events`, `addon_catalog`, `business_addons`, `business_entitlement_overrides`, `business_limit_overrides`, `billing_payments`, `billing_events` |
| POS copies (read-only) | `pos_bills`, `pos_customers`, `pos_sales_orders`, `pos_inventory_*`, and one `pos_*` collection per area |
| POS jobs | `pos_change_jobs`, `pos_provisioning_jobs`, `pos_profile_jobs`, `pos_product_jobs`, `pos_outlet_jobs`, `pos_privacy_erasures`, `pos_reconcile_schedule`, `pos_bridge_sync_runs` |
| Trail | `audit_logs` |

## 7. Where to change what

| I want to… | Change |
| --- | --- |
| Add an API area | New file in `backend/routes/` + `include_router` in `server.py` |
| Add a page to the menu | `frontend/src/lib/navigation.js` + a route in `App.js` |
| Change what a plan includes | `SEED_PLANS` / `*_FEATURES` in `backend/core/catalog.py` (synced into the database at startup) |
| Map an AdminCore feature to a POS feature | `backend/pos_entitlements.py` |
| Show a new POS area | `backend/pos_operations.py` + `frontend/src/lib/posOperations.js` (and the POS must export it) |
| Change a status word or label | `frontend/src/lib/wording.js` |
| Change who may do what | `backend/platform_rbac.py` (roles) and `backend/core/security.py` (checks) |
| Change what "needs attention" shows | `backend/routes/dashboard.py` |
| Anything inside the POS app itself | **Not here** — the POS repo. Write the request down for the POS team. |

## 8. House rules

- Every change goes through tests: `backend` unittest suite and `frontend` Jest + build (CI runs both).
  Pushing to `master` deploys to production, so work on a branch and merge when green.
- Secrets live only in the Render / Vercel dashboards and the private secrets file — never in code or chat.
- Never put test data in a real business. Use test fixtures, or a business clearly named "TEST".
- Backend Python files (`server.py`, `core/`, `routes/`) use Windows (CRLF) line endings; keep them.
- **Next clean-up:** move the POS-linked areas in section 4 out of `server.py` the same way (POS plumbing to
  `core/pos_client.py`, then one `routes/` file per area). Update this map when that lands.

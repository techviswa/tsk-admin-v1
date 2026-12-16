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
  server.py              App, all HTTP routes, startup — see section 4 (being split up, see section 8)
  pos_*.py               POS bridge helpers: sync worker, reconciliation, entitlements, exports, commands
  platform_rbac.py       Who on the Taskoora team may do what (permissions)
  auth_guard.py, mfa.py  Sign-in protection and two-step login
  saas_billing.py        Razorpay payments for subscriptions
  subscription_lifecycle.py  Trials ending, payment overdue, suspension
  production_config.py   Refuses to start in production with missing/weak settings
  report_pdf.py          PDF report exports
  test_*.py              Automatic tests (one file per area)
frontend/src/            AdminCore console (React)
  App.js                 Page routes
  pages/                 One file per screen
  components/layout/     Sidebar, top bar, search (Ctrl+K), shortcuts
  components/ui/         Shared building blocks (buttons, tables, dialogs) — shadcn/ui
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

The file is divided into labelled sections (search for the `====` banners). In order:

| Section | Route prefix | What it does |
| --- | --- | --- |
| Configuration, database, logging | — | Reads settings, connects to MongoDB |
| Auth utilities, audit helper, models | — | Tokens, permission checks, `create_audit_log`, request/response shapes |
| Auth routes | `/api/auth` | Sign in/out, refresh, two-step login |
| Client, business, outlet routes | `/api/clients`, `/api/businesses`, `/api/outlets` | Taskoora customers and their restaurants |
| Product, QR code, module routes | `/api/products`, `/api/qr-codes`, `/api/modules` | Menu items, QR codes, module switches |
| User, settings, feature flag, audit, integration routes | `/api/users` … `/api/integrations` | Team members, settings, activity log |
| Dashboard routes | `/api/dashboard` | Home page: stats, sales trend, "needs attention" |
| Plan, subscription, billing routes | `/api/plans`, `/api/subscriptions`, `/api/billing` | Pricing, plan changes, previews, Razorpay |
| POS admin operations | `/api/pos-admin` | Read-only POS data screens (sales, stock, staff…) |
| Control center | `/api/control-center` | Business control overview |
| POS project bridge | `/api/pos-bridge` | Sync jobs, imports, POS notifications (largest section) |
| Register routers, seed data, startup | — | Default plans/modules, database indexes, background workers |
| Request hygiene | — | Forgery (CSRF) check, request size limit, security headers, request IDs, error handling |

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
| Add a page to the menu | `frontend/src/lib/navigation.js` + a route in `App.js` |
| Change what a plan includes | `SEED_PLANS` / `*_FEATURES` in `server.py` (synced into the database at startup) |
| Map an AdminCore feature to a POS feature | `backend/pos_entitlements.py` |
| Show a new POS area | `backend/pos_operations.py` + `frontend/src/lib/posOperations.js` (and the POS must export it) |
| Change a status word or label | `frontend/src/lib/wording.js` |
| Change who may do what | `backend/platform_rbac.py` |
| Change what "needs attention" shows | `/dashboard/attention` in `server.py` |
| Anything inside the POS app itself | **Not here** — the POS repo. Write the request down for the POS team. |

## 8. House rules

- Every change goes through tests: `backend` unittest suite and `frontend` Jest + build (CI runs both).
  Pushing to `master` deploys to production, so work on a branch and merge when green.
- Secrets live only in the Render / Vercel dashboards and the private secrets file — never in code or chat.
- Never put test data in a real business. Use test fixtures, or a business clearly named "TEST".
- `server.py` uses Windows (CRLF) line endings; keep them.
- **Planned clean-up:** `server.py` (≈7,100 lines) will be split into one file per section of the table in
  section 4, with no change in behaviour. Update this map when that lands.

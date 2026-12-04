# POS ↔ AdminCore Phase 1 contract: visibility and feature control

Status: proposed, 2026-12-04. The POS side is implemented in `viswa pos table error/backend` (written below as `POS:`). AdminCore is built against the names in this document. AdminCore stays read-only for restaurant operational records. The only new write is the feature on/off control in §2.

## 0. Conventions every new export follows

- **Route.** `GET /api/sync/export/:resource`, behind the existing bridge key (`POS: src/core/sync/sync.routes.js:14`). Query parameters: `limit` (1–250), `offset`, `cursor`, optional `outlet_id`, and `consistent=true` / `export_id` for frozen snapshots (`sync.controller.js:29`).
- **Where to implement.** Add each resource as a `definitions` entry in `POS: src/core/sync/operational-exports.js:3`. It then joins `OPERATIONAL_EXPORT_RESOURCES`, which puts it in `ADMINCORE_SYNC_RESOURCES` (`sync.service.js:62`) and in the `paginated` list (`sync.service.js:844`). It is then served through the existing `bounded-id-v1` cursor and the `frozen-snapshot-v1` path with no further changes. Resources backed by StateDocument use `readExportPage(..., { idField: 'key' })` and a key prefix, the same way `privacy-erasures` does (`operational-exports.js:32-45`).
- **Envelope.** The existing `createSyncEnvelope` (`sync-contract.js:12`) is used unchanged: `success, resource, sync_source, tenant_id, business_id, outlet_id, count, last_synced_at, items, data, meta{sync_contract:"admincore-pos-v1", …, pagination{strategy, limit, offset, next_offset, has_more, complete_scope, next_cursor}}, sync_log_id`.
- **Fields on every row.** `id` (string, unique within the resource, used by AdminCore `external_id_for`), `business_id`, `tenant_id`, `tenantId`, `outlet_id` (string|null), `status` (string), `title` (string), `created_at` (ISO|null), `updated_at` (ISO|null). All other fields are snake_case.
- **Outlet filter.** If a resource is business-wide and `outlet_id` is supplied, the POS answers `400 EXPORT_OUTLET_FILTER_UNSUPPORTED`. Today the generic path throws a plain `Error` (`operational-exports.js:71`), which should be replaced with that error code.
- **Incremental sync.** Every resource is a full snapshot. AdminCore reconciles absent rows with `reconcile_snapshot` (`backend/pos_operations.py:34`). `updated_at` is for display and change detection only, and no `since` filter is required.
- **Permissions.** Each resource gets an entry in `POS: src/core/sync/export-access.js:3`. Bridge calls bypass the permission check (`export-access.js:19`), so the entry applies only to session users.
- **Secrets never leave the POS.** Fields ending `Enc`, webhook URL keys, verify tokens, raw IP hashes and data-URI images are never exported, even in masked form, unless this document says so explicitly.

## 1. New export resources

### 1.1 `cashier-shifts`
- **Source:** StateDocument `shift-history:shift_<businessId>_<uuid>`, written at close (`POS: src/core/billing/settlement.service.js:125`). Also the currently open shift, `shift:<businessId>:<outletId|all>` (`settlement.service.js:8`).
- **Paging:** prefix `shift-history:shift_${business.id}_` on `idField:'key'`. Because the shift id embeds the business id, this is an index range scan. Open shifts are a second group (`group:'open'`, prefix `shift:${business.id}:`), and a key is skipped if its id already appears in history.
- **Scoping:** per outlet. `outlet_id` filters on `data.outlet_id`. `outlet_id:null` means the business-level till.
- **Row:** `id` (shift id), `outlet_id`, `status` (`open|closed`), `title` (`"Shift <opened_by_name> <opened_at date>"`), `opened_at`, `opened_by` (user id), `opened_by_name`, `opening_cash` (number), `closed_at`, `closed_by`, `closed_by_name`, `closing_cash` (number|null), `expected_cash` (number|null), `variance` (number|null), `report` (object|null: the `summarize` output at `settlement.service.js:73-83`, i.e. `cash_sales, non_cash_sales, refunds, cash_refunds, pending_payment_amount, tips_collected, gift_card_redeemed, gift_card_sales_cash, gift_card_sales_other, gift_card_sales_pending, gift_card_refunds_cash, expected_cash, bill_count, generated_at`), `created_at`=`opened_at`, `updated_at`=StateDocument `updatedAt`.
- **Excluded:** nothing. The shift has no customer data.
- **Open shifts:** `report` is `null`. Do not call `summarize` inside an export.
- **Permission:** `['billing','reports']`.
- **Example:** `{"id":"shift_b1_9f..","business_id":"b1","tenant_id":"t1","tenantId":"t1","outlet_id":"o1","status":"closed","title":"Shift Ravi 2026-12-03","opened_at":"2026-12-03T03:30:00Z","opened_by":"u7","opened_by_name":"Ravi","opening_cash":2000,"closed_at":"2026-12-03T15:02:11Z","closed_by":"u7","closed_by_name":"Ravi","closing_cash":18420,"expected_cash":18450,"variance":-30,"report":{"cash_sales":16450,"bill_count":112,"…":"…"},"created_at":"2026-12-03T03:30:00Z","updated_at":"2026-12-03T15:02:11Z"}`
- **Cash-drawer report:** `/billing/cash-drawer` computes the same figures live. It is not exported separately, because closed shifts carry the frozen `report`.

### 1.2 `shift-swaps`
- **Source:** a single StateDocument `shift-swaps:<businessId>` holding an array capped at 500 (`POS: src/routes/legacy.routes.js:188-195`, record shape at `:889-899`, decisions at `:926`).
- **Paging:** single-page resource. Read the document, sort by `id`, and return every row in one page. Set `context.reads.default = { count: rows.length, last: null }` so that `finishExportCursor` reports `has_more:false`. Any `offset>0` returns `409 EXPORT_CURSOR_INVALID`.
- **Row:** `id`, `outlet_id:null`, `status` (`pending|approved|rejected|cancelled`), `title` (`"<requester_name> → <target_staff_name>"`), `requester_id`, `requester_name`, `target_staff_id`, `target_staff_name`, `requested_for` (ISO), `note` (≤500 characters), `decided_by`, `decided_at`, `created_at`, `updated_at`. Older records have no created_at, so use `requested_for` for it. `updated_at` is `decided_at` if set, otherwise `requested_for`.
- **Permission:** `['staff']`.
- **POS follow-up (not in Phase 1):** move swaps to per-record keys `shift-swap:<businessId>:<id>`.

### 1.3 `inventory-batches`
- **Source:** model `Batch` (`POS: prisma/schema.prisma:611`). Generic `definitions` path, `model:'batch'`.
- **Row:** `id`, `outlet_id`, `status` (`expired` if expiryDate < now, `near_expiry` if ≤7 days away, `depleted` if quantity ≤0, otherwise `active`), `title`=`batch_no`, `sku`, `batch_no`, `expiry_date` (ISO), `inventory_item_id` (string|null), `quantity` (number), `unit_cost` (number|null, Decimal→Number), `receipt_id`, `created_at`, `updated_at`.
- **Scoping:** `outlet_id` filters on `outletId`.
- **Permission:** `['inventory']`.
- **Feature switch:** export the batches even when `batch-tracking` is switched off. AdminCore shows them as dormant.

### 1.4 `qr-links`
- **Source:** model `QrLink` (`schema.prisma:701`). The serializer is in `src/features/sales-extensions/qr-studio/qr-links.service.js:81`.
- **Row:** `id`, `outlet_id`, `status` (`active|inactive`), `title`=`name`, `kind` (`menu|offer|review|card|link`), `name`, `token` (public: it is printed on the code), `config` (object, as validated at `qr-links.service.js:52-77`), `scan_count` (int), `last_scanned_at`, `created_at`, `updated_at`.
- **Permission:** `['qr_management']`.

### 1.5 `qr-link-scans`
- **Source:** model `QrLinkScan` (`schema.prisma:721`). Rows are append-only.
- **Row:** `id`, `outlet_id` (from the parent link), `status:"recorded"`, `title`=link name, `qr_link_id`, `scanned_at`, `created_at`=`updated_at`=`scanned_at`.
- **Excluded:** `ipHash` and `userAgent`. These are guest device data.
- **Optional filters:** `from` and `to` (ISO) on `scannedAt`. A filtered export makes `complete_scope:false`, which is the existing behaviour. AdminCore requests the last 90 days and must not reconcile deletions when `complete_scope` is false.
- **Permission:** `['qr_management']`.

### 1.6 `qr-brands`
- **Source:** StateDocument `qr-brand:<businessId>:<outletId|business>` (`src/features/sales-extensions/qr-studio/qr-brand.service.js:14`). Prefix `qr-brand:${business.id}:`, `idField:'key'`.
- **Row:** `id` (the key), `outlet_id` (null for the business default), `status:"active"`, `title` (`"<outlet name|Business> guest menu brand"`), `accent` (hex), `welcome`, `has_logo` (bool), `has_cover` (bool), `featured_product_ids` (string[] up to 6), `videos` (`[{title,url,embed_url}]`, up to 3), `updated_by`, `created_at:null`, `updated_at`.
- **Excluded:** `logo` and `cover`. They are data-URI images and too large to export.
- **Permission:** `['qr_management']`.

### 1.7 `dining-areas`
- **Why it is needed:** the `tables` export already puts `area_id` and `area_name` on every table row (`table-management.service.js:207-208`). But `listTables` returns `areas` separately, and `normalizeExportData` (`sync.service.js:108`) keeps only `items`. Areas with no tables, and each area's sort order and active flag, are therefore lost.
- **Source:** model `DiningArea` (`schema.prisma:642`).
- **Row:** `id`, `outlet_id:null`, `status` (`active|inactive`), `title`=`name`, `name`, `code`, `sort_order` (int), `table_count` (int, from `_count.tables`), `created_at`, `updated_at`.
- **Excluded:** `meta`, which is UI layout data.
- **Scoping:** business-wide.
- **Permission:** `['reservations','waiter_view']`.

### 1.8 `payment-gateway`
- **Source:** `PaymentGatewayConfig` (`schema.prisma:1244`) plus the latest `PaymentGatewayEvent` (`schema.prisma`, index `[businessId, createdAt]`). This is a single-row resource. If no config exists, return zero rows. Do not call `loadGatewayConfig`, because it upserts (`gateway.service.js:32-35`) and an export must not write.
- **Row:** `id` (config id), `outlet_id:null`, `status` (`enabled`, `incomplete` when enabled is false and any credential is missing, otherwise `disabled`), `title:"Razorpay"`, `provider`, `enabled` (bool), `mode` (`live|test|null`, derived as in `gateway.service.js:42`), `key_id_last4` (string|null), `key_secret_set` (bool), `webhook_secret_set` (bool), `last_event` (string|null), `last_event_at` (ISO|null), `created_at`, `updated_at`.
- **Excluded:** `keyId` (only the last 4 characters are exported), `keySecretEnc`, `webhookSecretEnc`, `webhookKey`, and `webhook_url`, which embeds `webhookKey`.
- **Permission:** `['settings']`.

### 1.9 `marketing-templates`
- **Source:** model `MarketingTemplate` (`schema.prisma:1155`).
- **Row:** `id`, `outlet_id:null`, `status:"active"`, `title`=`name`, `channel` (`whatsapp|sms`), `name`, `whatsapp_template_name`, `language`, `dlt_template_id`, `provider_template_id`, `body`, `variables` (array), `created_at`, `updated_at`.
- **Permission:** `['marketing']`.

### 1.10 `marketing-config`
- **Source:** `MarketingConfig` (`schema.prisma:1124`). Single row. Base it on `serializeConfig` (`src/core/marketing/marketing.service.js:50`) but take a narrower set of fields.
- **Row:** `id`, `outlet_id:null`, `status` (`enabled` when WhatsApp or SMS is enabled, otherwise `disabled`), `title:"Marketing channels"`, `whatsapp_enabled`, `whatsapp_configured` (bool: phone id and token set), `whatsapp_access_token_set`, `whatsapp_app_secret_set`, `sms_enabled`, `sms_provider`, `sms_sender_id`, `sms_dlt_entity_id`, `sms_credentials_set` (bool), `send_window_start`, `send_window_end`, `utc_offset_minutes`, `weekly_cap`, `whatsapp_cost_per_message`, `sms_cost_per_message` (numbers), `created_at`, `updated_at`.
- **Excluded:** every `*Enc` field, `whatsappVerifyToken`, `smsWebhookKey`, the whole `webhooks` object (its URLs embed keys), `whatsappPhoneNumberId`, `whatsappBusinessAccountId`, and the per-key `sms_credentials_set` map. That map echoes `account_sid` and `messaging_service_sid` in clear (`marketing.service.js:64`).
- **Permission:** `['marketing']`.

### 1.11 `pay-profiles`
- **Source:** `PayProfile` (`schema.prisma:1031`).
- **Privacy position:** the profile is forward-looking pay plus statutory identity, which goes beyond what an operator needs. Actual pay is already visible through the `payslips` export (`operational-exports.js:6`). Phase 1 therefore exports only structure and completeness.
- **Row:** `id`, `outlet_id:null`, `status` (`active|inactive`), `title`=user name, `user_id`, `user_name`, `pay_type` (`monthly|daily|hourly`), `pf_enabled`, `esi_enabled`, `overtime_eligible`, `allowance_count` (int), `deduction_count` (int), `statutory_ids_complete` (bool: PAN and UAN present, plus `esiNumber` when ESI is enabled), `bank_details_complete` (bool: bankName, last4 and ifsc present), `created_at`, `updated_at`.
- **Excluded:** `monthlySalary`, `dailyRate`, `hourlyRate`, `basicPercent`, `allowances`, `deductions` amounts, `professionalTax`, `pan`, `uan`, `esiNumber`, `bankName`, `bankAccountLast4`, `ifsc`.
- **Permission:** `['payroll']`.

### 1.12 `report-schedules`
- **Source:** StateDocument `report-schedule:<businessId>:sch_<uuid>` (`src/core/reports/report-schedules.js:22`, record at `:96-97`). Use the prefix `report-schedule:${business.id}:sch_`. That prefix excludes the `…:run:…` claim keys (`:24`).
- **Row:** `id`, `outlet_id:null`, `status` (`active|paused`), `title` (`REPORT_KEYS[report_key] + " · " + frequency`), `report_key`, `format`, `frequency`, `recipient_count` (int), `recipient_domains` (string[]), `last_run_at`, `last_status`, `last_period` (`{from,to}`|null), `created_by_name`, `created_at`, `updated_at`.
- **Excluded:** recipient addresses. They are personal email addresses.
- **Permission:** `['reports']`.

### 1.13 `printer-jobs`
- **Source:** StateDocument `print:<businessId>:<uuid>` (`src/services/printer/printer.service.js:5`). Prefix `print:${business.id}:`. It cannot match `printer-agent:` because the colon follows `print`.
- **Row:** `id`, `outlet_id:null`, `status` (`queued|printing|completed|failed`), `title` (`"<type> → <target>"`), `type`, `target`, `copies`, `auto_print`, `error` (string|null, ≤200 characters), `claimed_by`, `claimed_at`, `completed_at`, `created_at`, `updated_at`.
- **Excluded:** `payload`, which holds receipt contents including customer details.
- **Optional filters:** `from` and `to`.
- **Permission:** `['settings']`.

### 1.14 `backup-status`
- **Source:** StateDocument `backup-status:<businessId>` (`src/core/backup/backup.service.js:15`, written at `:47-52`). Single row. If the document is absent, return zero rows.
- **Row:** `id:"backup-status:<businessId>"`, `outlet_id:null`, `status` (`verified` if `last_verified`, `failed` if last_failure_at > last_success_at, `never` if neither is set), `title:"Nightly off-site backup"`, `last_success_at`, `last_verified`, `last_bytes`, `last_failure_at`, `last_error`, `storage`, `created_at:null`, `updated_at`.
- **Excluded:** the platform document `system-backup:status`, which is never exported per tenant.
- **Permission:** `['settings']`.

### 1.15 Resource names

None of these names may collide with `normalizeAdminCoreSyncResource` aliases (`admincore-sync-log.repository.js:3-22`). `printers`, `printer-settings` and `hardware-printers` already alias to `hardware`, which is why the jobs resource is called `printer-jobs`.

## 2. Feature control

Today `/api/features/:businessId` is session-only (`src/core/features/features.routes.js:9-13`). AdminCore's only indirect lever is `PUT /admincore/tenants/:id/subscription` with `enabled_features`. That call **overwrites every business toggle** (`saas.service.js:257` → `featureToggleService.setFeaturesForBusiness`, a delete-all plus createMany at `featureToggleService.js:76-87`).

Outlet toggles (`OutletFeatureToggle`) are written by `outlets.service.js:700-725`. They are **not enforced**: `featureMiddleware` checks the business level only (`shared/middleware/feature.middleware.js:18`).

### 2.1 `GET /api/admincore/tenants/:businessId/features?tenant_id=<t>`

Uses `requireAdmincoreBridgeKey`. If `tenant_id` does not match the business: `403 ADMINCORE_TENANT_MISMATCH`.

```json
{ "success": true, "data": {
  "business_id": "b1", "tenant_id": "t1", "plan": "growth",
  "plan_features": ["kot","qr-studio","table-management"],
  "allowed_features": ["kot","qr-studio","table-management"],
  "registry": [{"key":"kot","label":"Kitchen Order Tickets","domain":"kitchen","description":"…"}],
  "business": [{"feature_key":"kot","enabled":true,"allowed":true,"in_plan":true,"source":"saved"}],
  "outlets": [{"outlet_id":"o1","outlet_name":"MG Road","features":[{"feature_key":"kot","enabled":false,"effective":false}]}],
  "outlet_toggles_enforced": false,
  "version": "sha256-of-canonical-state", "updated_at": "2026-12-04T09:00:00Z" } }
```

- `plan_features` = `getPlan(plan).features ∩ FEATURE_KEYS_SET`.
- `allowed_features` = `saasService.getPlanFeatures()` ∩ `FEATURE_KEYS_SET` (`saas.service.js:112-116`). This is the plan, or the stored `enabled_features` entitlement when one exists.
- `business[].enabled` comes from `getEnabledFeaturesAsync` (`featureToggleService.js:42`).
- `source` is `saved` when FeatureToggle rows exist and `plan_default` otherwise (the fallback at `:56-58`).
- `effective` = business enabled AND outlet enabled.

### 2.2 `PUT /api/admincore/tenants/:businessId/features`

```json
{ "tenant_id": "t1", "request_id": "fc_20261204_ab12cd34",
  "expected_version": "sha256…",
  "business": {"kot": true, "barcode": false},
  "outlets": {"o1": {"kot": false}},
  "allow_outside_plan": false,
  "reason": "Customer asked to pause KOT during kitchen refit",
  "actor": {"id": "ac_user_9", "email": "ops@taskoora.com", "name": "Ops"} }
```

**Validation, applied in this order:**

| Condition | Error |
|---|---|
| Missing or mismatched `tenant_id` | `403 ADMINCORE_TENANT_MISMATCH` |
| `request_id` does not match `/^[a-zA-Z0-9_-]{8,100}$/` | `400 ADMINCORE_INVALID_REQUEST_ID` |
| `actor.id` missing, or `reason` empty or over 500 characters | `400 FEATURE_CONTROL_INVALID` |
| `business` and `outlets` both absent or empty, or any value not boolean | `400 FEATURE_CONTROL_INVALID` |
| Key not in `FEATURE_KEYS_SET` | `400 FEATURE_UNKNOWN` (`details.features`) |
| Outlet not in this business | `404 OUTLET_NOT_FOUND` |
| Turning on a business key that is not in `allowed_features` and not already on, with `allow_outside_plan` false | `403 FEATURE_NOT_IN_PLAN` (`details.features`). Same semantics as `featuresService.assertWithinPlan`, `features.service.js:8-23` |
| `expected_version` given and stale | `409 FEATURE_STATE_CHANGED` (`details.current_version`) |
| `x-admincore-actor-mode: tenant` | `400 ADMINCORE_ACTOR_MODE_UNSUPPORTED`. Phase 1 is operator (platform) only |

**Semantics:**

- **Merge, not replace.** Keys that are not listed keep their state. The POS computes the full set and writes it with a tx-aware variant of `setFeaturesForBusiness`, so it runs inside the same transaction.
- **Turning off** is always allowed.
- **`allow_outside_plan:true`** adds the key to the stored `enabled_features` entitlement in the same transaction, so it survives `assertWithinPlan`. The response lists the key in `overrides_applied`.
- **Outlet values** are stored with an outlet-toggle upsert, the same one used at `outlets.service.js:713`. An outlet key may be turned on while the business key is off: it is stored, and `effective` reports false.
- **Idempotency.** Wrap the write in `operationalWrite({ businessId, kind: 'feature-control', payload })` (`shared/utils/operational-write.js:21`). Replaying the same `request_id` with the same body returns the stored result. The same `request_id` with a different body returns `409` (message as in `operational-write.js:16`; set code `IDEMPOTENCY_KEY_REUSED`). A request that changes nothing returns `200` with `changed: []`.
- **Response `200`:** the same shape as §2.1, plus `changed: [{scope:"business"|"outlet", outlet_id, feature_key, from, to}]` and `overrides_applied: []`.

**Side effects, all required:**

1. Call `saasService.invalidateAccess(businessId)`.
2. Call `publishChange({ businessId, resource: "features" })` (`services/realtime/realtime.service.js`) so open POS screens refresh.
3. Write an audit row with `recordAdminCoreSyncLog` (`admincore-sync-log.repository.js:32`): `direction:"admincore_to_pos"`, `resource:"feature-toggles"`, `metadata:{request_id, actor, reason, changed, overrides_applied}`. It goes in the same transaction by passing `tx` as `client`.

### 2.3 Fix that ships with §2: subscription PUT must stop resetting toggles

Change `saas.service.js:257` so that a subscription update:

1. Turns off any toggle whose key is no longer allowed.
2. Turns on keys that are newly allowed. These are the keys in the new allowed set but not the old one.
3. Leaves every other toggle as it is.

Without this fix, the next entitlement sync from AdminCore (`backend/pos_entitlements.py:28`) silently undoes every switch an operator or owner has changed.

**AdminCore-side bug.** The AdminCore entitlements mapping has no entry for `qr-studio` (`backend/pos_entitlements.py:3-16`). As a result, `enabled_features` never contains it, and QR Studio is not allowed for tenants synced from AdminCore. Add `"qr-studio"` with an AdminCore feature code, plus `MODULES["qr-studio"]`.

## 3. The four synthetic exports

| Resource | What it returns today (`POS: src/core/sync/sync.service.js`) | Phase 1 decision |
|---|---|---|
| `hardware` | Lines 973-982. One fixed row, `id:"hardware_<businessId>"`, `resource_type:"operational_config"`, `status:"disabled"`, `metadata:{printer_jobs_are_runtime_only:true, persisted_hardware_devices:false}`. Both claims are false: jobs and agents are persisted (`printer.service.js:5,39`). | **Repoint to real data.** One row per printer agent from `printer-agent:<businessId>:*`: `id` (`printer-agent:<businessId>:<agent_id>`), `status` (`online` if `last_seen_at` < 2 minutes ago, else `offline`), `title` = agent id, `agent_id`, `version`, `printers` (array of names), `last_seen_at`, `updated_at`. AdminCore `hardware-printers` keeps working unchanged. Jobs are in `printer-jobs`. |
| `notifications` | Lines 984-992. One fixed row with `status:"enabled"` and `metadata:{admincore_webhook_enabled:true, resource_notifications:[all resources]}`, hard-coded and not read from configuration. | **Remove** from `ADMINCORE_SYNC_RESOURCES`. |
| `import-export` | Lines 993-1009. One row per entry of `ADMINCORE_SYNC_RESOURCES`, `status:"completed"`, `export_endpoint`, `import_supported` (true only for businesses, outlets, products and staff), `export_supported:true`. This is a static catalog. | **Remove.** Replaced by `capabilities.exports` (§5). |
| `webhooks` | Lines 1010-1018. One fixed row, `status:"connected"` regardless of configuration, `metadata:{sync_status_webhook:"ADMINCORE_SYNC_WEBHOOK_URL", secret_exposed:false}`. | **Remove.** The real integration state is in `payment-gateway` and `marketing-config`. |

A removed resource returns the existing `400 UNSUPPORTED_SYNC_RESOURCE` (`sync.service.js:1023`).

**AdminCore handling.** When `capabilities.exports` is present, AdminCore must not request a resource that is not listed. It marks that resource's collection `source_present:false` with reason `not_provided_by_pos` and shows "Not provided by POS" instead of an error. It must also tolerate `400 UNSUPPORTED_SYNC_RESOURCE` from an older or newer POS in the same way. Its `integrations-webhooks` view reads `payment-gateway` and `marketing-config`.

## 4. Plan alignment

**The facts today:**

- The POS plans are `starter`, `growth` and `enterprise` (`src/core/saas/saas-plans.js:1-37`).
- Their `features` arrays mix eight enforced `FEATURE_KEYS` (`shared/constants/feature.constants.js`) with labels that no backend checks: `billing`, `products`, `reports`, `staff` and `inventory`.
- Limits are enforced through `saasService.assertWithinLimit` (`saas.service.js:306`, `shared/middleware/saasLimit.middleware.js:25`).

**Canonical catalog.** The POS owns it and serves it at **`GET /api/admincore/plans`**, behind the bridge key. Response: `{success, data:{version:1, plans:[…], admincore_map:{…}}}`.

| key | name | core_modules (always on, not switchable) | feature_keys (enforced, switchable) | limits outlets/staff/products/qr_tables/monthly_orders |
|---|---|---|---|---|
| `starter` | Starter | billing, products, reports, staff | table-management | 1 / 5 / 250 / 15 / 1000 |
| `growth` | Growth | same | table-management, kot, qr-studio, **inventory** | 3 / 25 / 2000 / 100 / 10000 |
| `enterprise` | Enterprise | same | all 9 keys (adds barcode, batch-tracking, outlet-inventory-allocation, outlet-purchase-orders, delivery-route-plan) | unlimited (null) |

**AdminCore → POS mapping** (single source; replaces `saas_billing.py:23` and `pos_entitlements.py:19`): `free→starter`, `starter→starter`, `pro→growth`, `business→enterprise`, `enterprise→enterprise`. The free plan keeps starter features and is differentiated only by `limits` overrides sent on the subscription PUT.

**Labels that need real enforcement:**

- **`inventory` is the only label that differs between plans.** Add `INVENTORY: "inventory"` to `FEATURE_KEYS` (`module.constants.js:32`) and to `FEATURE_REGISTRY`. Wrap `inventoryRoutes` with `featureMiddleware(FEATURE_KEYS.INVENTORY)` at `src/routes/module-registry.js:72-77`.
- Billing's own stock deduction is **not** gated. That keeps orders working when the module is off.
- **`billing`, `products`, `reports` and `staff`** are in every plan. Move them from `features` to `core_modules` in `saas-plans.js`. No check is needed: they are not switchable, and AdminCore must not offer a toggle for them.

## 5. Capability advertisement

Today `GET /api/admincore/capabilities` returns `{success:true, data:{product_commands:1, outlet_commands:1, export_paging:3, privacy_erasures:1, frozen_exports:1, actor_checks:1}}` (`src/core/admincore/admincore.routes.js:62`). Phase 1 adds these fields and keeps the existing ones:

```json
"exports": ["…every key in ADMINCORE_SYNC_RESOURCES after §3…"],
"feature_control": 1,
"plan_catalog": 1,
"synthetic_exports_removed": 1,
"export_contract": 2
```

- `exports` is generated from `ADMINCORE_SYNC_RESOURCES`, never written by hand.
- `feature_control: 1` means §2.1, §2.2 and the §2.3 fix are all deployed.
- `export_contract: 2` means every resource in §1 follows the §0 conventions and the four synthetic changes are live.
- AdminCore requests a new resource only if it appears in `exports`, and uses the feature routes only if `feature_control === 1`. It must keep working when all of these fields are missing (the old POS).

## 6. Kirana and Bakery

`frontend/src/App.js:454-469` serves `/modules/kirana` and `/modules/bakery` to any user with the `settings` permission. The pages are placeholders (`frontend/src/modules/kirana/pages/KiranaPlaceholderPage.jsx`, `frontend/src/modules/bakery/pages/BakeryPlaceholderPage.jsx`). The module flags default to `false` (`frontend/src/core/modules/utils/clientModules.js:3-7`), but no route checks `isClientModuleEnabled`. Onboarding templates still offer both (`frontend/src/core/platform/templates/businessTemplates.js:71,91`).

**Recommendation: hide them in Phase 1, don't build them.**

- Remove both routes, or wrap them in a guard that redirects unless `isModuleEnabled('kirana' | 'bakery')`.
- Drop the two templates from onboarding.
- Do not add them to `FEATURE_KEYS`.
- AdminCore lists them as "Not available" without a toggle.
- Building either module is a separate product decision. Each needs its own data model; for example, Kirana needs loose-weight SKUs and credit (khata) ledgers.

## 7. POS test checklist

**For each §1 resource:**

- [ ] The envelope matches §0, and `meta.pagination.strategy` is `bounded-id-v1`.
- [ ] Paging 1 to 250 per page, followed through `next_cursor` to the end, gives no repeats and no gaps.
- [ ] `consistent=true` returns `202`, then `frozen-snapshot-v1` pages.
- [ ] Rows from a second business never appear (two-tenant fixture).
- [ ] `outlet_id` filters per-outlet resources, and business-wide resources return `400 EXPORT_OUTLET_FILTER_UNSUPPORTED`.
- [ ] Session-user access follows `export-access.js`.

**Secret and privacy assertions:** search the serialized JSON and assert that none of these appear:

- [ ] `Enc` fields, `webhookKey`, `smsWebhookKey`, `whatsappVerifyToken`, any `/webhook/` URL, or more than the last 4 characters of `keyId` (`payment-gateway`, `marketing-config`).
- [ ] `ipHash` or `userAgent` (`qr-link-scans`).
- [ ] Salary or rate figures, `pan`, `uan`, `ifsc`, or bank fields (`pay-profiles`).
- [ ] Email addresses (`report-schedules`).
- [ ] `payload` (`printer-jobs`).
- [ ] `data:` URIs (`qr-brands`).

**Source-specific cases:**

- [ ] `report-schedules` excludes `…:run:…` claim keys.
- [ ] `cashier-shifts` includes an open shift once, and a closed shift once (not twice).
- [ ] `shift-swaps` with `offset>0` returns `409`.
- [ ] `payment-gateway` export does not create a config row.
- [ ] `backup-status` with no document returns zero rows.

**Feature control:**

- [ ] GET returns `plan_default` before any save and `saved` after.
- [ ] PUT merges: unlisted keys are unchanged.
- [ ] Enabling a key outside the plan returns `403`; with `allow_outside_plan` it succeeds and stays enabled after a later `assertWithinPlan`.
- [ ] Unknown key → `400`. Foreign outlet → `404`. Stale version → `409`.
- [ ] Replaying a `request_id` returns the identical result; the same id with a different body → `409`.
- [ ] The audit row and `publishChange` fire, and the toggle change is visible through `featureMiddleware` right after the PUT (cache invalidated).

**Subscription change:**

- [ ] A subscription PUT with the same `enabled_features` leaves a disabled toggle disabled.
- [ ] A downgrade turns off keys that are no longer allowed.
- [ ] An upgrade turns on keys that are newly allowed.

**Synthetic exports, plans and capabilities:**

- [ ] `notifications`, `import-export` and `webhooks` return `400 UNSUPPORTED_SYNC_RESOURCE`.
- [ ] `hardware` returns one row per agent, with online/offline based on `last_seen_at`.
- [ ] `capabilities.exports` equals `ADMINCORE_SYNC_RESOURCES`, and every listed resource answers `200`.
- [ ] `GET /api/admincore/plans` matches `saas-plans.js`.
- [ ] Inventory routes return `403 FEATURE_DISABLED` on starter while billing still deducts stock.

**Frontend:**

- [ ] `/modules/kirana` and `/modules/bakery` redirect when the module is disabled.

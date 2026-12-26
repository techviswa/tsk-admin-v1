from default_outlet import create_default_outlet_once
from pos_passwords import hash_pos_password

import os
import secrets
import hmac
import hashlib
import json
import uuid
import requests
from fastapi.responses import JSONResponse
import asyncio
import re
import time
import math
import threading
from datetime import datetime, timezone, timedelta
from typing import Optional

from fastapi import FastAPI, APIRouter, HTTPException, Request, Response, Query
from fastapi.responses import StreamingResponse
from starlette.concurrency import run_in_threadpool
from starlette.middleware.cors import CORSMiddleware
from bson import ObjectId
from pymongo import ReturnDocument
from pymongo.errors import PyMongoError, DuplicateKeyError
from pos_sync_worker import PosSyncWorker
from pos_operations import OPERATIONS, register_operations, reconcile_snapshot
from pos_privacy import ProjectionPrivacy, privacy_secrets
from pos_export_client import await_export
from operations_health import queue_health
from pos_projection import (
    summarize as summarize_pos_collection,
    require_local_write,
    payment_groups,
    report_filter,
    bill_revenue_expression,
    bill_revenue,
    kitchen_groups,
)
from pos_reconciliation import PosReconciler, import_lease
from pos_access import tenant_read_scope, management_role
from pos_product_commands import ProductCommands
from pos_profile_updates import PosProfileUpdates
from pos_entitlements import pos_entitlement_payload, FEATURES as POS_FEATURE_CODES, LIMITS as POS_LIMIT_CODES, PLANS as POS_PLAN_MAPPING
from report_pdf import build_report, render_report_pdf, render_report_csv
from business_assignments import recover_business_assignments
from pos_retry import retry_after_seconds, rate_limit_delay
import subscription_lifecycle
import subscription_dates
import backups
import pos_password_check
import access_policy
import shop_details
import uptime_watch
import billing_emails
import email_service
import saas_billing
from platform_rbac import ALL_ROLES, PLATFORM_ROLES, can_assign_role, has_platform_permission, is_platform_staff

# ---- Split-out modules (see docs/ARCHITECTURE.md) ----
from core.catalog import ADDON_CATALOG, CORE_FEATURE_MODULES, FEATURE_TO_MODULE, POS_RESOURCE_MODULES, SEED_PLANS, SYSTEM_MODULES
from core.config import (
    ADMINCORE_API_KEY,
    POS_CORE_API_BASE_URL,
    POS_CORE_API_KEY,
    POS_CORE_OWNER_EMAIL,
    POS_CORE_OWNER_PASSWORD,
    POS_CORE_RATE_LIMIT_COOLDOWN_SECONDS,
    POS_CORE_REQUEST_INTERVAL_SECONDS,
    POS_CORE_REQUEST_TIMEOUT_SECONDS,
    POS_PROVISIONING_INITIAL_DELAY_SECONDS,
    POS_PROVISIONING_MAX_ATTEMPTS,
    POS_PROVISIONING_RETRY_DELAYS_SECONDS,
    POS_PROVISIONING_WORKER_ENABLED,
    POS_PROVISIONING_WORKER_INTERVAL_SECONDS,
    PRODUCTION_CONFIG_STATUS,
    ROOT_DIR,
    logger,
)
from core.models import (
    BaseModel,
    BusinessAddonCreate,
    BusinessCreate,
    BusinessProvisionRequest,
    BusinessUpdate,
    EntitlementOverrideCreate,
    FreeAccessGrant,
    ShopDetails,
    LimitOverrideCreate,
    OutletCreate,
    OutletUpdate,
    POSAdminRecord,
    POSAdminRecordUpdate,
    ProductCreate,
    ProductSourceLink,
    ProductUpdate,
    SubscriptionCreate,
    SubscriptionUpdate,
    TrialExtension,
    ManualPaymentCreate,
    UserCreate,
    UserUpdate,
)
from routes.auth import MfaReset, auth_router, send_security_notice
from routes.team import team_router
from core.pos_read_scope import POS_ADMIN_RESOURCES, pos_business_filter, pos_read_filter
from routes.audit_logs import audit_router
from core.database import client, db
from routes.clients import client_router, validate_client_business_ids
from routes.control_center import control_center_router
from core.audit import create_audit_log
from routes.dashboard import dashboard_router
from core.entitlements import (
    enforce_business_count_limit,
    enforce_limit,
    ensure_business_module_row,
    get_business_entitlements,
    require_business_module_enabled,
    require_module_for_business_scope,
    seed_business_defaults,
)
from routes.feature_flags import ff_router
from core.security import (
    client_ip_for,
    get_current_user,
    network_key_for,
    off_loop,
    hash_password,
    require_business_admin_scope,
    require_business_management,
    require_platform_permission,
    require_reason,
    require_record_owner_candidate,
    require_roles,
    validate_business_access,
    validate_business_access_many,
)
from routes.integrations import integration_router
from core.naming import make_outlet_code, unique_business_slug
from routes.modules import module_router
from routes.plans import plan_router
from routes.qr_codes import qr_code_response, qr_code_router, validate_qr_code_type, validate_target_url
from routes.settings import settings_router
POS_CORE_RATE_LIMIT_UNTIL = 0.0
pos_request_lock = threading.Lock()
pos_next_request_at = 0.0

# ===== APP =====
from error_reporting import init_error_reporting
from request_limits import SlidingWindowLimiter
import housekeeping

# Sentry (only when SENTRY_DSN is set), before the app is created so its errors are reported too.
init_error_reporting()
# The interactive API pages list every route; in production they are only useful to an attacker.
_API_DOCS_ON = not PRODUCTION_CONFIG_STATUS.get("production") or os.environ.get("API_DOCS_ENABLED", "").lower() == "true"
app = FastAPI(title="AdminCore API", version="1.0.0",
              docs_url="/docs" if _API_DOCS_ON else None, redoc_url="/redoc" if _API_DOCS_ON else None,
              openapi_url="/openapi.json" if _API_DOCS_ON else None)
api_router = APIRouter(prefix="/api")

@api_router.get("/health")
async def health_check():
    return {
        "status": "ok",
        "service": "admincore",
        "environment": "production" if PRODUCTION_CONFIG_STATUS.get("production") else "development",
        "revision": os.environ.get("RENDER_GIT_COMMIT", "local"),
        "time": datetime.now(timezone.utc).isoformat(),
        "pos_configured": bool(POS_CORE_API_BASE_URL),
        "production_config_ok": PRODUCTION_CONFIG_STATUS.get("ok", True),
        # Configuration detail is reconnaissance material; the log carries it for operators.
        **({} if PRODUCTION_CONFIG_STATUS.get("production") else {"production_config_errors": PRODUCTION_CONFIG_STATUS.get("errors", [])}),
    }

@api_router.get("/ready")
async def readiness_check():
    if not PRODUCTION_CONFIG_STATUS.get("ok", True):
        raise HTTPException(status_code=503, detail="Service configuration requires attention")
    try:
        await db.command("ping")
    except PyMongoError:
        raise HTTPException(status_code=503, detail="Database is not ready")
    return {"ready": True}

@api_router.post('/operations/sentry-test')
async def sentry_test_error(request: Request):
    """Super admins only: crash on purpose so the error-alert chain (Sentry) can be checked end to end."""
    user = await get_current_user(request)
    require_platform_permission(user, 'monitoring.test')  # only the Super admin role ('*') has this
    # A short code, not a timestamp: the privacy filter would turn a long number into "[number]".
    raise RuntimeError(f"Sentry test error {uuid.uuid4().hex[:6]}")



@api_router.post('/operations/email-test')
async def email_test(request: Request):
    """Super admins only: send one email to yourself to check the Google Workspace settings."""
    user = await get_current_user(request)
    require_platform_permission(user, 'monitoring.test')
    if not email_service.configured():
        raise HTTPException(status_code=409, detail={"code": "EMAIL_NOT_SET_UP",
                            "message": "Email is not set up. Add SMTP_USERNAME and SMTP_PASSWORD in Render, then try again."})
    body = ("<p>This is a test from the Taskoora admin panel. If you are reading it, password reset emails "
            "and payment receipts will reach people too.</p>")
    try:
        await email_service.send(user["email"], "Taskoora email test", "This is a test from the Taskoora admin panel. Email is working.",
                                 email_service.wrap_html("Email is working", body), raise_errors=True)
    except Exception as exc:
        code = getattr(exc, "smtp_code", None)
        hint = ("Google refused the sign-in. Check that SMTP_PASSWORD is an app password for SMTP_USERNAME."
                if code in (534, 535) else "The mail server did not accept the email.")
        raise HTTPException(status_code=502, detail={"code": "EMAIL_FAILED", "message": f"{hint} ({exc.__class__.__name__}{f' {code}' if code else ''})"})
    await create_audit_log(None, user["id"], user["email"], "email_test_sent", "settings", None)
    return {"sent_to": user["email"]}



@api_router.get('/operations/backups')
async def backup_status(request: Request):
    user = await get_current_user(request)
    require_platform_permission(user, 'audit.read')
    return await backups.status(db)


@api_router.post('/operations/backups/run')
async def backup_run_now(request: Request):
    """Super admins only: take a backup now (also used to check the storage settings)."""
    user = await get_current_user(request)
    require_platform_permission(user, 'monitoring.test')
    if not backups.configured():
        raise HTTPException(status_code=409, detail={"code": "BACKUPS_NOT_SET_UP", "message": "Backups are not set up yet."})
    if await db.backup_runs.find_one({"status": "running", "started_at": {"$gte": (datetime.now(timezone.utc) - timedelta(minutes=15)).isoformat()}}, {"_id": 1}):
        raise HTTPException(status_code=409, detail={"code": "BACKUP_RUNNING", "message": "A backup is already running."})
    try:
        run = await backups.run_backup(db, logger)
    except backups.BackupError as exc:
        raise HTTPException(status_code=502, detail={"code": "BACKUP_FAILED", "message": str(exc)})
    await create_audit_log(None, user["id"], user["email"], "backup_run", "settings", run["id"], {"key": run["key"], "bytes": run["bytes"]})
    return run



@api_router.get('/operations/uptime')
async def uptime_status(request: Request):
    """What AdminCore sees of the POS (checked every 5 minutes)."""
    user = await get_current_user(request)
    require_platform_permission(user, 'audit.read')
    return {"monitors": await uptime_watch.status(db), "alerts_to": bool(uptime_watch.alert_address())}


@api_router.get('/operations/health')
async def operations_health(request: Request):
    user = await get_current_user(request)
    require_platform_permission(user, 'audit.read')
    queues = await queue_health(db)
    bridge = {'configured': bool(POS_CORE_API_BASE_URL), 'healthy': False}
    if POS_CORE_API_BASE_URL:
        try:
            result = await pos_core_session_request('GET', 'admincore/capabilities', use_login=False)
            capabilities = result.get('data', result)
            bridge.update(capabilities=capabilities, healthy=all(capabilities.get(key) == 1 for key in
                          ['product_commands', 'outlet_commands', 'privacy_erasures', 'frozen_exports']))
        except Exception:
            bridge['error'] = 'Authenticated POS bridge check failed; inspect server logs and paired configuration'
    indexes = {'healthy': not INDEX_FAILURES, 'problems': list(INDEX_FAILURES)}
    healthy = queues['healthy'] and bridge['healthy'] and indexes['healthy']
    return JSONResponse({**queues, 'healthy': healthy, 'bridge': bridge, 'indexes': indexes, 'checked_at': datetime.now(timezone.utc).isoformat()},
                        status_code=200 if healthy else 503, headers={'Cache-Control': 'private, no-store'})

def pos_error_detail(exc: Exception):
    if isinstance(exc, HTTPException):
        return exc.detail
    return str(exc)

def summarize_response_text(text: str) -> str:
    raw = (text or "").strip()
    if not raw:
        return ""
    if "<html" in raw.lower() or "<!doctype" in raw.lower():
        title_match = re.search(r"<title[^>]*>(.*?)</title>", raw, flags=re.IGNORECASE | re.DOTALL)
        title = re.sub(r"\s+", " ", title_match.group(1)).strip() if title_match else "HTML error page"
        body = re.sub(r"<style.*?</style>|<script.*?</script>", " ", raw, flags=re.IGNORECASE | re.DOTALL)
        body = re.sub(r"<[^>]+>", " ", body)
        body = re.sub(r"\s+", " ", body).strip()
        return f"{title}: {body[:240]}"
    return raw[:300]

def compact_bridge_error_detail(detail) -> dict:
    if not isinstance(detail, dict):
        return {"message": str(detail)}
    compact = {
        key: value
        for key, value in detail.items()
        if key in ["code", "resource", "endpoint", "status_code", "url", "context", "message", "tried", "retry_after_seconds"]
    }
    response = detail.get("response")
    if response is not None:
        compact["response"] = summarize_response_text(response) if isinstance(response, str) else response
    return compact

def requests_error_detail(exc: requests.RequestException, context: str) -> dict:
    response = getattr(exc, "response", None)
    detail = {
        "code": "POS_CORE_REQUEST_FAILED",
        "message": str(exc),
        "context": context,
    }
    if response is not None:
        detail.update({
            "status_code": response.status_code,
            "url": response.url,
        })
        try:
            detail["response"] = response.json()
        except ValueError:
            detail["response"] = summarize_response_text(response.text)
    return detail

def pos_rate_limit_seconds_remaining() -> int:
    return max(0, math.ceil(POS_CORE_RATE_LIMIT_UNTIL - time.time()))

def mark_pos_rate_limited(response=None) -> int:
    global POS_CORE_RATE_LIMIT_UNTIL
    cooldown = retry_after_seconds(response.headers.get("Retry-After") if response is not None else None,
                                  time.time(), POS_CORE_RATE_LIMIT_COOLDOWN_SECONDS)
    POS_CORE_RATE_LIMIT_UNTIL = max(POS_CORE_RATE_LIMIT_UNTIL, time.time() + cooldown)
    return pos_rate_limit_seconds_remaining()

def send_pos_request(session, method, url, **kwargs):
    global pos_next_request_at
    # All bridge callers, including pagination and login, share the same pacing: requests to the POS start at
    # least POS_CORE_REQUEST_INTERVAL_SECONDS apart. The lock is held only long enough to take the next start
    # time. Holding it across the request itself made every other caller (a plan change, a suspension, a
    # payment) wait for as long as a slow POS took to answer the one in front, up to 20 seconds each.
    with pos_request_lock:
        raise_if_pos_rate_limited(url)
        start_at = max(time.monotonic(), pos_next_request_at)
        pos_next_request_at = start_at + POS_CORE_REQUEST_INTERVAL_SECONDS
    delay = start_at - time.monotonic()
    if delay > 0:
        time.sleep(delay)
        raise_if_pos_rate_limited(url)  # the POS may have asked everyone to slow down while this one waited
    response = session.request(method, url, **kwargs)
    if response.status_code == 429:
        mark_pos_rate_limited(response)
        raise_if_pos_rate_limited(url)
    return response

def raise_if_pos_rate_limited(resource: str):
    remaining = pos_rate_limit_seconds_remaining()
    if remaining > 0:
        raise HTTPException(status_code=429, detail={
            "code": "POS_RATE_LIMITED",
            "resource": resource,
            "retry_after_seconds": remaining,
            "message": f"POS is rate limiting bridge requests. AdminCore paused POS sync for {remaining} seconds to avoid making it worse.",
        })

def pos_core_login(session: requests.Session, headers: dict, email: Optional[str] = None, password: Optional[str] = None):
    raise_if_pos_rate_limited("auth/login")
    login_email = (email or POS_CORE_OWNER_EMAIL or "").strip().lower()
    login_password = password or POS_CORE_OWNER_PASSWORD
    if not login_email or not login_password:
        return
    login_url = f"{POS_CORE_API_BASE_URL}/api/auth/login"
    last_exc = None
    for attempt in range(3):
        try:
            response = send_pos_request(session, "POST",
                login_url,
                json={"email": login_email, "password": login_password},
                headers=headers,
                timeout=POS_CORE_REQUEST_TIMEOUT_SECONDS,
            )
            if response.status_code == 429:
                cooldown = mark_pos_rate_limited(response)
                raise HTTPException(status_code=429, detail={
                    "code": "POS_RATE_LIMITED",
                    "resource": "auth/login",
                    "retry_after_seconds": cooldown,
                    "message": f"POS login is rate limited. AdminCore paused POS calls for {cooldown} seconds.",
                })
            response.raise_for_status()
            return
        except HTTPException:
            raise
        except requests.RequestException as exc:
            last_exc = exc
            status = getattr(getattr(exc, "response", None), "status_code", None)
            if status not in [502, 503, 504] or attempt == 2:
                break
            time.sleep(2 * (attempt + 1))
    raise last_exc

async def mark_business_pos_status(business_id: str, status: str, error=None, extra: Optional[dict] = None):
    update = {
        "pos_provisioning_status": status,
        "pos_synced": status == "synced",
        "pos_last_provision_attempt_at": datetime.now(timezone.utc).isoformat(),
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    if status == "synced":
        update.update({"pos_synced": True, "pos_provisioning_error": "", "pos_provisioning_error_detail": None})
    elif error is not None:
        detail = compact_bridge_error_detail(error) if isinstance(error, dict) else error
        update.update({
            "pos_synced": False,
            "pos_provisioning_error": bridge_error_message(detail),
            "pos_provisioning_error_detail": detail,
        })
    if extra:
        update.update(extra)
    await db.businesses.update_one({"id": business_id}, {"$set": update})

def sanitize_business_doc(business: Optional[dict]) -> Optional[dict]:
    if not business:
        return business
    sanitized = {k: v for k, v in business.items() if k not in ["_id", "pos_owner_password"]}
    sanitized["pos_owner_password_set"] = bool(business.get("pos_owner_password"))
    mapping_ready = bool(business.get("pos_external_id") and business.get("pos_tenant_id"))
    linked = bool(business.get("pos_external_id") or business.get("pos_tenant_id") or business.get("pos_synced") or business.get("pos_bridge_default"))
    sanitized["pos_connection_state"] = "connected" if mapping_ready else "setup_required" if linked else "not_configured"
    sanitized["operational_ready"] = mapping_ready and business.get("status") == "active" and (
        business.get("pos_provisioning_status") == "synced" if business.get("pos_provisioning_status")
        else bool(business.get("pos_synced"))
    )
    return sanitized

def sanitize_business_docs(businesses: list) -> list:
    return [sanitize_business_doc(business) for business in businesses]

async def rollback_failed_business_create(business_id: str, actor_id: str, owner_email: str = ""):
    cleanup_collections = [
        db.businesses,
        db.business_modules,
        db.settings,
        db.outlets,
        db.products,
        db.qr_codes,
        db.subscriptions,
        db.business_addons,
        db.feature_flags,
        db.integrations,
        db.pos_sales_orders,
        db.pos_bills,
        db.pos_payments,
        db.pos_tables,
        db.pos_reservations,
        db.pos_customers,
        db.pos_kitchen_kot,
        db.pos_inventory_admin,
        db.pos_inventory_movements,
        db.pos_staff_shifts,
        db.pos_reports_analytics,
    ]
    for collection in cleanup_collections:
        await collection.delete_many({"business_id": business_id})
    await db.businesses.delete_one({"id": business_id})
    # Audit records are evidence; a rolled-back business keeps its trail.
    await create_audit_log(business_id, actor_id, None, "rolled_back", "business", business_id, {"reason": "provisioning failed"})
    await db.users.update_one({"id": actor_id}, {"$pull": {"business_ids": business_id}})
    if owner_email:
        owner = await db.users.find_one({"email": owner_email}, {"_id": 0, "id": 1, "business_ids": 1, "role": 1})
        if owner:
            remaining = [bid for bid in owner.get("business_ids", []) if bid != business_id]
            if remaining:
                await db.users.update_one({"id": owner["id"]}, {"$set": {"business_ids": remaining, "updated_at": datetime.now(timezone.utc).isoformat()}})
            elif owner.get("role") == "business_owner":
                await db.users.delete_one({"id": owner["id"]})
            else:
                await db.users.update_one({"id": owner["id"]}, {"$set": {"business_ids": [], "updated_at": datetime.now(timezone.utc).isoformat()}})

def next_pos_provisioning_retry_at(attempts: int) -> str:
    delay = POS_PROVISIONING_RETRY_DELAYS_SECONDS[min(max(attempts - 1, 0), len(POS_PROVISIONING_RETRY_DELAYS_SECONDS) - 1)]
    return (datetime.now(timezone.utc) + timedelta(seconds=delay)).isoformat()

async def queue_pos_provisioning_job(
    business_id: str,
    owner_name: Optional[str],
    owner_email: Optional[str],
    owner_password: Optional[str],
    actor: Optional[dict],
    run_after: Optional[str] = None,
) -> dict:
    now_ts = datetime.now(timezone.utc).isoformat()
    job = {
        "id": str(ObjectId()),
        "business_id": business_id,
        "owner_name": owner_name or "",
        "owner_email": (owner_email or "").strip().lower(),
        "owner_password": hash_pos_password(owner_password),
        "actor_id": (actor or {}).get("id", "system"),
        "actor_email": (actor or {}).get("email", "system"),
        "status": "pending",
        "attempts": 0,
        "max_attempts": POS_PROVISIONING_MAX_ATTEMPTS,
        "last_error": "",
        "run_after": run_after or (datetime.now(timezone.utc) + timedelta(seconds=POS_PROVISIONING_INITIAL_DELAY_SECONDS)).isoformat(),
        "created_at": now_ts,
        "updated_at": now_ts,
    }
    active = await db.pos_provisioning_jobs.find_one({"business_id": business_id, "status": {"$in": ["pending", "retrying", "running"]}}, {"id": 1})
    if active:
        raise HTTPException(status_code=409, detail="POS provisioning is already queued or running for this business")
    try:
        await db.pos_provisioning_jobs.find_one_and_update(
            {"_id": f"provision:{business_id}", "status": {"$nin": ["pending", "retrying", "running"]}},
            {"$set": job, "$unset": {"steps": "", "lease": "", "result": "", "finished_at": ""}},
            upsert=True, return_document=ReturnDocument.AFTER,
        )
    except DuplicateKeyError as exc:
        raise HTTPException(status_code=409, detail="POS provisioning is already queued or running for this business") from exc
    await mark_business_pos_status(
        business_id,
        "pending",
        extra={"pos_provisioning_job_id": job["id"], "pos_provisioning_error": ""},
    )
    return {k: v for k, v in job.items() if k not in ["_id", "owner_password"]}

async def run_pos_provisioning_job(job: dict):
    business_id = job.get("business_id")
    if not business_id:
        return
    attempts = int(job.get("attempts") or 0) + 1
    now_ts = datetime.now(timezone.utc).isoformat()
    actor = {
        "id": job.get("actor_id") or "system",
        "email": job.get("actor_email") or "system",
    }
    lease = secrets.token_hex(16)
    job_filter = {"id": job["id"], "lease": lease}
    claim = await db.pos_provisioning_jobs.update_one(
        {"id": job["id"], "status": {"$in": ["pending", "retrying"]}, "attempts": attempts - 1},
        {"$set": {"status": "running", "lease": lease, "attempts": attempts, "last_attempt_at": now_ts, "updated_at": now_ts}},
    )
    if not claim.modified_count:
        return
    async def checkpoint(step, value):
        saved = await db.pos_provisioning_jobs.update_one(job_filter, {"$set": {f"steps.{step}": value}})
        if not saved.matched_count:
            raise HTTPException(status_code=409, detail="Provisioning job lease was replaced")
    current_step = "business"
    async def progress(step):
        nonlocal current_step
        current_step = step
        timestamp = datetime.now(timezone.utc).isoformat()
        saved = await db.pos_provisioning_jobs.update_one(job_filter, {
            "$set": {"current_step": step, "updated_at": timestamp},
            "$push": {"history": {"$each": [{"step": step, "status": "running", "attempt": attempts, "at": timestamp}], "$slice": -100}},
        })
        if not saved.matched_count:
            raise HTTPException(status_code=409, detail="Provisioning job lease was replaced")
        await db.businesses.update_one({"id": business_id, "pos_provisioning_job_id": job["id"]},
                                      {"$set": {"pos_provisioning_step": step}})
    try:
        if attempts > int(job.get("max_attempts") or POS_PROVISIONING_MAX_ATTEMPTS):
            raise HTTPException(status_code=503, detail="Provisioning retry limit reached after worker restart")
        result = await asyncio.wait_for(provision_business_end_to_end(
            business_id,
            owner_name=job.get("owner_name"),
            owner_email=job.get("owner_email"),
            owner_password=job.get("owner_password"),
            actor=actor,
            enqueue_on_failure=False,
            steps=job.get("steps", {}),
            checkpoint=checkpoint,
            progress=progress,
        ), timeout=300)
        if not result.get("configured"):
            raise HTTPException(status_code=503, detail="This AdminCore is not connected to a POS yet")
        await push_access_state_after_provisioning(business_id)
        await apply_pending_shop_details(business_id)
        await db.pos_provisioning_jobs.update_one(
            job_filter,
            {"$set": {"status": "synced", "current_step": "complete", "result": result, "owner_password": "", "finished_at": datetime.now(timezone.utc).isoformat(), "updated_at": datetime.now(timezone.utc).isoformat()},
             "$push": {"history": {"$each": [{"step": "complete", "status": "synced", "attempt": attempts, "at": datetime.now(timezone.utc).isoformat()}], "$slice": -100}}},
        )
    except Exception as exc:
        detail = pos_error_detail(exc)
        cooldown = rate_limit_delay(detail)
        status = "failed" if not cooldown and attempts >= int(job.get("max_attempts") or POS_PROVISIONING_MAX_ATTEMPTS) else "retrying"
        update = {
            "status": status,
            "last_error": detail,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        if status == "retrying":
            update["run_after"] = next_pos_provisioning_retry_at(attempts)
            if cooldown:
                update["attempts"] = attempts - 1
                update["run_after"] = max(update["run_after"], (datetime.now(timezone.utc) + timedelta(seconds=cooldown)).isoformat())
        else:
            update["owner_password"] = ""
            update["finished_at"] = datetime.now(timezone.utc).isoformat()
        saved = await db.pos_provisioning_jobs.update_one(job_filter, {"$set": update,
            "$push": {"history": {"$each": [{"step": current_step, "status": status, "attempt": attempts, "at": update["updated_at"]}], "$slice": -100}}})
        if saved.matched_count:
            await mark_business_pos_status(business_id, "failed" if status == "failed" else "pending", detail)

async def process_due_pos_provisioning_jobs(limit: int = 1):
    if pos_rate_limit_seconds_remaining() > 0:
        return
    now_ts = datetime.now(timezone.utc).isoformat()
    stale_running_before = (datetime.now(timezone.utc) - timedelta(minutes=15)).isoformat()
    await db.pos_provisioning_jobs.update_many(
        {"status": "running", "updated_at": {"$lte": stale_running_before}},
        {"$set": {"status": "retrying", "run_after": now_ts, "updated_at": now_ts}},
    )
    cursor = db.pos_provisioning_jobs.find(
        {
            "status": {"$in": ["pending", "retrying"]},
            "run_after": {"$lte": now_ts},
        },
        {"_id": 0},
    ).sort("created_at", 1).limit(limit)
    async for job in cursor:
        await run_pos_provisioning_job(job)

async def pos_provisioning_worker():
    while True:
        try:
            await process_due_pos_provisioning_jobs()
        except Exception as exc:
            logger.warning("POS provisioning worker failed: %s", exc)
        await asyncio.sleep(POS_PROVISIONING_WORKER_INTERVAL_SECONDS)

OWNER_EMAIL_NOT_ALLOWED = ("This email already belongs to someone who is not an owner (for example a manager or staff member "
                           "of another business, or Taskoora staff). Making them an owner would change what they can do "
                           "everywhere, so use a different email for this owner.")


async def owner_email_status(email: str, business_id: Optional[str] = None) -> dict:
    """What happens if this email becomes the owner of a business: a new login, an existing owner, or refused."""
    email = (email or "").strip().lower()
    existing = await db.users.find_one({"email": email}, {"_id": 0, "id": 1, "name": 1, "role": 1, "business_ids": 1}) if email else None
    if not existing:
        return {"status": "new"}
    if business_id and business_id in (existing.get("business_ids") or []) and existing.get("role") == "business_owner":
        return {"status": "owner_of_this_business"}
    if existing.get("role") == "business_owner":
        names = [b["name"] async for b in db.businesses.find({"id": {"$in": existing.get("business_ids") or []}}, {"_id": 0, "name": 1})]
        return {"status": "existing_owner", "owner_name": existing.get("name"), "businesses": names}
    return {"status": "not_allowed"}


async def require_owner_email_allowed(email: str, confirmed: bool, actor: dict, business_id: Optional[str] = None):
    """Never promote a manager, staff member or Taskoora staff to owner, and never add a business to an existing
    owner's account without staff confirming it (an owner adding their own business counts as confirmed)."""
    state = await owner_email_status(email, business_id)
    if state["status"] == "not_allowed":
        raise HTTPException(status_code=409, detail={"code": "OWNER_EMAIL_NOT_ALLOWED", "message": OWNER_EMAIL_NOT_ALLOWED})
    own_email = (actor.get("email") or "").strip().lower() == (email or "").strip().lower()
    if state["status"] == "existing_owner" and not confirmed and not own_email:
        raise HTTPException(status_code=409, detail={
            "code": "OWNER_EMAIL_IN_USE", "owner_name": state.get("owner_name"), "businesses": state.get("businesses"),
            "message": "This email already owns another business. Confirm that this business should be added to the same owner's account."})


async def ensure_business_owner_user(
    business_id: str,
    owner_name: Optional[str],
    owner_email: Optional[str],
    owner_password: Optional[str],
) -> Optional[dict]:
    email = (owner_email or "").strip().lower()
    if not email:
        return await db.users.find_one({"business_ids": business_id, "role": "business_owner"}, {"_id": 0, "password_hash": 0})
    existing = await db.users.find_one({"email": email}, {"_id": 0, "password_hash": 0})
    now_ts = datetime.now(timezone.utc).isoformat()
    if existing:
        if business_id in (existing.get("business_ids") or []) and existing.get("role") == "business_owner":
            return existing
        if existing.get("role") != "business_owner":
            # A role applies to every business the person belongs to, so promoting them would also make them an
            # owner where they are only a manager or staff member.
            raise HTTPException(status_code=409, detail={"code": "OWNER_EMAIL_NOT_ALLOWED", "message": OWNER_EMAIL_NOT_ALLOWED})
        await db.users.update_one({"id": existing["id"]}, {"$addToSet": {"business_ids": business_id}, "$set": {"updated_at": now_ts}})
        existing["business_ids"] = list(dict.fromkeys([*(existing.get("business_ids") or []), business_id]))
        return existing
    if not owner_password:
        raise HTTPException(status_code=400, detail="Owner password is required to create the business owner login")
    if owner_password.startswith("pbkdf2$"):
        raise HTTPException(status_code=400, detail="Create the AdminCore owner before retrying POS provisioning")
    if len(owner_password) < 8:
        raise HTTPException(status_code=400, detail="Owner password must be at least 8 characters")
    doc = {
        "id": str(ObjectId()),
        "email": email,
        "password_hash": hash_password(owner_password),
        "name": (owner_name or email.split("@")[0]).strip(),
        "role": "business_owner",
        "business_ids": [business_id],
        "status": "active",
        "created_at": now_ts,
        "updated_at": now_ts,
    }
    await db.users.insert_one(doc)
    return {k: v for k, v in doc.items() if k not in {"_id", "password_hash"}}

async def provision_business_end_to_end(
    business_id: str,
    owner_name: Optional[str] = None,
    owner_email: Optional[str] = None,
    owner_password: Optional[str] = None,
    actor: Optional[dict] = None,
    enqueue_on_failure: bool = True,
    steps: Optional[dict] = None,
    checkpoint=None,
    progress=None,
) -> dict:
    if not POS_CORE_API_BASE_URL:
        await mark_business_pos_status(business_id, "not_configured")
        return {"configured": False, "message": "POS bridge is not configured"}
    await mark_business_pos_status(business_id, "pending")
    steps = dict(steps or {})
    async def record_step(name, value):
        if checkpoint:
            await checkpoint(name, value)
        steps[name] = value
    async def report_step(name):
        if progress:
            await progress(name)
    try:
        provisioned = steps.get("business")
        if not provisioned:
            await report_step("business")
            provisioned = await provision_admin_business_to_pos(business_id)
            await record_step("business", provisioned)
        business = await db.businesses.find_one({"id": business_id}, {"_id": 0})
        await report_step("owner")
        owner = await ensure_business_owner_user(
            business_id,
            owner_name,
            owner_email,
            owner_password,
        )
        if not owner:
            raise HTTPException(status_code=400, detail="Business owner email and password are required before POS provisioning can complete")
        if steps.get("owner_id") != owner["id"]:
            await push_admin_user_to_pos(owner, owner_password, allow_generated_password=False, target_business_id=business_id)
            await record_step("owner_id", owner["id"])
        await report_step("outlet")
        outlet = await ensure_default_outlet_for_business(
            business_id,
            user=actor,
            sync_to_pos=True,
            pos_business_id=(business or {}).get("pos_external_id") or provisioned.get("business_id"),
            pos_tenant_id=(business or {}).get("pos_tenant_id") or provisioned.get("tenant_id"),
        )
        if not outlet or not outlet.get("pos_external_id") or not outlet.get("pos_synced"):
            raise HTTPException(status_code=502, detail="POS default outlet identity was not verified")
        await report_step("verification")
        verified_owner = await db.users.find_one({"id": owner["id"]}, {"_id": 0})
        owner_link = ((verified_owner or {}).get("pos_links") or {}).get(business_id, {})
        if (not verified_owner or not owner_link.get("user_id")
                or owner_link.get("business_id") != provisioned.get("business_id")
                or owner_link.get("tenant_id") != provisioned.get("tenant_id")):
            raise HTTPException(status_code=502, detail="POS owner identity was not verified")
        await mark_business_pos_status(
            business_id,
            "synced",
            extra={
                "pos_synced_at": datetime.now(timezone.utc).isoformat(),
                "pos_provisioning_step": "complete",
                "pos_owner_email": owner.get("email", ""),
                "pos_owner_id": owner_link["user_id"],
                "pos_default_outlet_id": outlet["pos_external_id"],
            },
        )
        return {"configured": True, "business": provisioned, "owner": {k: v for k, v in owner.items() if k != "password_hash"}, "outlet": outlet}
    except Exception as exc:
        detail = pos_error_detail(exc)
        if enqueue_on_failure:
            await queue_pos_provisioning_job(business_id, owner_name, owner_email, owner_password, actor, next_pos_provisioning_retry_at(1))
        await mark_business_pos_status(business_id, "failed", detail)
        if actor:
            await create_audit_log(business_id, actor["id"], actor["email"], "provision_failed", "business", business_id, {"error": detail})
        if isinstance(exc, HTTPException):
            raise
        raise HTTPException(status_code=502, detail=f"POS provisioning failed: {detail}") from exc


# ===================================================================
# BUSINESS ROUTES
# ===================================================================
business_router = APIRouter(prefix="/businesses", tags=["businesses"])

@business_router.get("")
async def list_businesses(request: Request):
    user = await get_current_user(request)
    if is_platform_staff(user):
        businesses = await db.businesses.find({}, {"_id": 0}).to_list(100)
    else:
        businesses = await db.businesses.find({"id": {"$in": user.get("business_ids", [])}}, {"_id": 0}).to_list(100)
    for business in businesses:
        if business.get('pos_external_id') and business.get('pos_tenant_id'):
            await enqueue_pos_read_snapshot('businesses', business['id'])
    # Whether the POS is open depends on the subscription, so the list says so (a business can be "active"
    # here while its POS is still closed, waiting for the first payment).
    subs = await db.subscriptions.find({"business_id": {"$in": [b["id"] for b in businesses]}},
                                       {"_id": 0, "id": 1, "business_id": 1, "status": 1, "awaiting_payment": 1, "trial_end": 1, "current_period_end": 1}).to_list(200)
    by_business = {sub["business_id"]: sub for sub in subs}
    result = sanitize_business_docs(businesses)
    for business in result:
        sub = by_business.get(business["id"]) or {}
        business["subscription_id"] = sub.get("id")
        business["subscription_status"] = sub.get("status")
        business["awaiting_payment"] = sub.get("awaiting_payment")
    return result

@business_router.post("")
async def create_business(data: BusinessCreate, request: Request):
    user = await get_current_user(request)
    # Restaurants are onboarded by Taskoora staff. A restaurant's own owner or staff must not be able to
    # create restaurants (and with them new owner accounts for any email address).
    if not has_platform_permission(user, "businesses.write"):
        raise HTTPException(status_code=403, detail="Only the Taskoora team can add restaurants")
    # With no subscription, business.plan is what decides entitlements, so it is a commercial grant:
    # only staff who may manage subscriptions can start a business on anything but the default plan.
    if data.plan != "starter" and not has_platform_permission(user, "subscriptions.write"):
        raise HTTPException(status_code=403, detail="Plans are assigned by Taskoora. New businesses start on the starter plan.")
    await enforce_business_count_limit(user)
    pending_shop_details = shop_details_payload(data.shop_details)
    owner_email = (data.owner_email or "").strip().lower()
    owner_name = (data.owner_name or "").strip()
    owner_password = data.owner_password or ""
    if POS_CORE_API_BASE_URL:
        if not owner_email:
            raise HTTPException(status_code=400, detail="Owner email is required so the business can login to POS")
        if not owner_password or len(owner_password) < 8:
            raise HTTPException(status_code=400, detail="Owner password must be at least 8 characters")
    if owner_email:
        await require_owner_email_allowed(owner_email, data.confirm_existing_owner, user)
    qr_setup_mode = (data.qr_setup_mode or "none").lower()
    if qr_setup_mode not in ["none", "link", "local"]:
        raise HTTPException(status_code=400, detail="qr_setup_mode must be none, link, or local")
    if qr_setup_mode == "link" and not data.qr_organization_id:
        raise HTTPException(status_code=400, detail="qr_organization_id is required when linking an existing QR workspace")
    if qr_setup_mode == "local" and not data.qr_target_url:
        raise HTTPException(status_code=400, detail="qr_target_url is required for local QR setup")
    if qr_setup_mode == "local":
        validate_target_url(data.qr_target_url or "")
        validate_qr_code_type(data.qr_code_type)
    slug = await unique_business_slug(data.name)
    biz_id = str(ObjectId())
    now_ts = datetime.now(timezone.utc).isoformat()
    doc = {
        "id": biz_id,
        "name": data.name,
        "slug": slug,
        "type": data.type,
        "plan": data.plan,
        "status": "active",
        "branding": data.branding,
        "owner_id": user["id"],
        "qr_organization_id": data.qr_organization_id or "",
        "qr_setup_mode": qr_setup_mode,
        "pos_provisioning_status": "pending" if POS_CORE_API_BASE_URL else "not_configured",
        "pos_provisioning_error": "",
        "pos_owner_email": owner_email,
        "created_at": now_ts,
        "updated_at": now_ts,
    }
    if pending_shop_details:
        doc["pending_shop_details"] = pending_shop_details
    await db.businesses.insert_one(doc)
    if not is_platform_staff(user):
        await db.users.update_one({"id": user["id"]}, {"$addToSet": {"business_ids": biz_id}})
    await seed_business_defaults(biz_id)
    await create_audit_log(biz_id, user["id"], user["email"], "created", "business", biz_id, {"name": data.name, "plan": data.plan})
    owner = await ensure_business_owner_user(
        biz_id,
        owner_name or data.name,
        owner_email,
        owner_password,
    )
    created_outlet = await ensure_default_outlet_for_business(biz_id, user=user, sync_to_pos=False)
    pos_job = None
    if POS_CORE_API_BASE_URL:
        pos_job = await queue_pos_provisioning_job(
            biz_id,
            owner_name=owner_name or data.name,
            owner_email=owner_email,
            owner_password=owner_password,
            actor=user,
        )
    created_qr_code = None
    if qr_setup_mode == "local":
        outlet_doc = created_outlet or await ensure_default_outlet_for_business(biz_id, user=user, sync_to_pos=bool(POS_CORE_API_BASE_URL))
        qr_doc = {
            "id": str(ObjectId()),
            "name": f"{outlet_doc['name']} QR Menu",
            "type": validate_qr_code_type(data.qr_code_type),
            "target_url": validate_target_url(data.qr_target_url or ""),
            "business_id": biz_id,
            "outlet_id": outlet_doc["id"],
            "qr_restaurant_id": "",
            "description": "Created during business setup",
            "status": "active",
            "token": secrets.token_urlsafe(12) if validate_qr_code_type(data.qr_code_type) == "dynamic" else "",
            "scan_count": 0,
            "last_scan_at": None,
            "created_by": user["id"],
            "created_at": now_ts,
            "updated_at": now_ts,
        }
        await db.qr_codes.insert_one(qr_doc)
        await create_audit_log(biz_id, user["id"], user["email"], "created", "qr_code", qr_doc["id"], {"name": qr_doc["name"], "type": qr_doc["type"]})
        created_qr_code = qr_code_response({k: v for k, v in qr_doc.items() if k != "_id"}, request)
    created_doc = await db.businesses.find_one({"id": biz_id}, {"_id": 0})
    return {
        **sanitize_business_doc(created_doc),
        "created_owner": owner,
        "created_outlet": created_outlet,
        "created_qr_code": created_qr_code,
        "pos_provisioned": False,
        "pos_provisioning_job": pos_job,
    }

POS_PROFILE_FIELDS = {'shopName', 'gst', 'address', 'phone', 'taxRate', 'footer', 'receiptOfferTitle', 'receiptOfferMessage', 'currency',
                      'paymentMethods', 'business_id', 'tenant_id', 'updated_at', 'persisted', 'gstScheme', 'legalName', 'fssai'}

def shop_details_payload(details) -> dict:
    """The POS bridge fields for the shop details staff filled in, checked. Empty when nothing was filled in."""
    if details is None:
        return {}
    try:
        return shop_details.clean(details.model_dump() if hasattr(details, "model_dump") else details)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

async def send_shop_details_to_pos(business: dict, payload: dict) -> dict:
    """Save shop details in the POS, which owns them, and keep the copy the POS returns."""
    headers = await pos_headers_for_admin_business(business["id"])
    endpoint = f"admincore/business-profile/{business['pos_external_id']}"
    current = await pos_core_session_request('GET', endpoint, params={'tenant_id': business.get('pos_tenant_id')}, extra_headers=headers, use_login=False)
    current = current.get('data', current)
    result = await pos_core_session_request('PUT', endpoint, extra_headers=headers, use_login=False,
        json={'tenant_id': business.get('pos_tenant_id'), 'expected_updated_at': current['updated_at'], **payload})
    profile = result.get('data', result)
    await db.businesses.update_one({"id": business["id"]}, {
        "$set": {"pos_profile": {key: value for key, value in profile.items() if key in POS_PROFILE_FIELDS},
                 "pos_source_updated_at": profile['updated_at'], "updated_at": datetime.now(timezone.utc).isoformat()},
        "$unset": {"pending_shop_details": "", "shop_details_error": ""}})
    return profile

async def apply_pending_shop_details(business_id: str):
    """Shop details typed while adding a restaurant wait here until its POS account exists. A failure must not
    undo the new account: it is kept on the business so staff can see it and save the details again."""
    business = await db.businesses.find_one({"id": business_id}, {"_id": 0})
    if not business or not business.get("pending_shop_details") or not await business_linked_to_pos(business_id):
        return
    try:
        await send_shop_details_to_pos(business, business["pending_shop_details"])
    except Exception as exc:
        logger.warning("Shop details for business %s were not saved in the POS: %s", business_id, pos_error_detail(exc))
        await db.businesses.update_one({"id": business_id}, {"$set": {"shop_details_error": str(pos_error_detail(exc))[:300]}})

@business_router.put("/{business_id}/shop-details")
async def update_shop_details(business_id: str, data: ShopDetails, request: Request):
    """Phone, address, GST and FSSAI for the restaurant's bills. Saved in the POS, or kept until its POS account exists."""
    user = await get_current_user(request)
    business = await require_business_admin_scope(user, business_id, permission="businesses.write", owner_only=True)
    payload = shop_details_payload(data)
    if not payload:
        raise HTTPException(status_code=400, detail="Fill in at least one shop detail")
    if not await business_linked_to_pos(business_id):
        await db.businesses.update_one({"id": business_id}, {"$set": {"pending_shop_details": {**(business.get("pending_shop_details") or {}), **payload}}})
        return {"saved": "pending", "message": "Saved. These details go to the POS as soon as its account is ready."}
    profile = await send_shop_details_to_pos(business, payload)
    await create_audit_log(business_id, user["id"], user["email"], "updated", "shop_details", business_id, {"fields": sorted(payload.keys())})
    return {"saved": "pos", "pos_profile": {key: value for key, value in profile.items() if key in POS_PROFILE_FIELDS}}

@business_router.get("/owner-email-check")
async def check_owner_email(request: Request, email: str = Query(..., max_length=254)):
    """For Taskoora staff adding a business: is this owner email new, an existing owner, or not allowed?"""
    user = await get_current_user(request)
    require_platform_permission(user, "businesses.write")
    return await owner_email_status(email)


@business_router.post("/{business_id}/provision-pos", status_code=202)
async def provision_business_to_pos_endpoint(business_id: str, data: BusinessProvisionRequest, request: Request):
    if not POS_CORE_API_BASE_URL:
        raise HTTPException(status_code=503, detail="This AdminCore is not connected to a POS yet")
    user = await get_current_user(request)
    # Setting up a restaurant on the POS creates or links an owner login for any email address, so like adding
    # a restaurant it is for Taskoora staff only. A restaurant's own owner must not be able to do it.
    if not has_platform_permission(user, "businesses.write"):
        raise HTTPException(status_code=403, detail="Only the Taskoora team can set up a restaurant on the POS")
    await validate_business_access(user, business_id)
    owner_email = (data.owner_email or "").strip().lower()
    owner_password = data.owner_password or ""
    if POS_CORE_API_BASE_URL:
        if not owner_email:
            raise HTTPException(status_code=400, detail="Owner email is required so the business can login to POS")
        if not owner_password or len(owner_password) < 8:
            raise HTTPException(status_code=400, detail="Owner password must be at least 8 characters")
    await require_owner_email_allowed(owner_email, data.confirm_existing_owner, user, business_id)
    await ensure_business_owner_user(
        business_id,
        data.owner_name,
        owner_email,
        owner_password,
    )
    await db.businesses.update_one(
        {"id": business_id},
        {"$set": {"pos_owner_email": owner_email, "updated_at": datetime.now(timezone.utc).isoformat()}, "$unset": {"pos_owner_password": ""}},
    )
    job = await queue_pos_provisioning_job(
        business_id,
        owner_name=data.owner_name,
        owner_email=owner_email,
        owner_password=owner_password,
        actor=user,
    )
    business = await db.businesses.find_one({"id": business_id}, {"_id": 0})
    return {"message": "POS provisioning queued", "pos_provisioned": False,
            "pos_provisioning_job": job, "business": sanitize_business_doc(business)}

@business_router.get("/{business_id}")
async def get_business(business_id: str, request: Request):
    user = await get_current_user(request)
    return sanitize_business_doc(await validate_business_access(user, business_id))

BUSINESS_STATUSES = ["active", "suspended", "inactive"]

@business_router.put("/{business_id}")
async def update_business(business_id: str, data: BusinessUpdate, request: Request):
    user = await get_current_user(request)
    business = await require_business_admin_scope(user, business_id, permission="businesses.write", owner_only=True)
    update_data = {k: v for k, v in data.model_dump().items() if v is not None and k not in {"reason", "expected_source_updated_at"}}
    if 'name' in update_data:
        update_data['name'] = update_data['name'].strip()
        if not update_data['name']:
            raise HTTPException(400, 'Business name cannot be blank')
    # The UI echoes plan/status back on every edit; unchanged values are not a change request.
    for field in ("plan", "status"):
        if field in update_data and update_data[field] == business.get(field):
            update_data.pop(field)
    # Plan and lifecycle state are platform-controlled. A customer must never set their own.
    if "plan" in update_data and not has_platform_permission(user, "subscriptions.write"):
        raise HTTPException(status_code=403, detail="Plan changes are managed by Taskoora")
    reason = None
    if "status" in update_data:
        if not has_platform_permission(user, "businesses.suspend"):
            raise HTTPException(status_code=403, detail="Business status is managed by Taskoora")
        if update_data["status"] not in BUSINESS_STATUSES:
            raise HTTPException(status_code=400, detail=f"status must be one of: {', '.join(BUSINESS_STATUSES)}")
        reason = require_reason(data.reason)
        # Tell the customer application first: a state the POS never saw must not be recorded as applied.
        await push_business_lifecycle_to_pos(business, update_data["status"])
    if 'name' in update_data and update_data['name'] != business.get('name') and business.get('pos_external_id'):
        name = update_data['name'].strip()
        if not name or len(name) > 120:
            raise HTTPException(400, 'Business name must contain 1 to 120 characters')
        if not data.expected_source_updated_at:
            await enqueue_pos_read_snapshot('businesses', business_id)
            raise HTTPException(409, 'Refresh this business from POS before renaming it; its source version is required.')
        headers = await pos_headers_for_admin_business(business_id)
        result = await pos_core_session_request('PUT', f"admincore/business-profile/{business['pos_external_id']}",
            json={'tenant_id': business.get('pos_tenant_id'), 'shopName': name, 'expected_updated_at': data.expected_source_updated_at},
            extra_headers=headers, use_login=False)
        profile = result.get('data', result)
        update_data.update({'name': profile['shopName'], 'pos_profile': profile, 'pos_source_updated_at': profile['updated_at']})
    update_data["updated_at"] = datetime.now(timezone.utc).isoformat()
    target = {"id": business_id}
    if update_data.get('pos_source_updated_at'):
        target['$or'] = [{'pos_source_updated_at': business.get('pos_source_updated_at')}, {'pos_source_updated_at': update_data['pos_source_updated_at']}]
    result = await db.businesses.update_one(target, {"$set": update_data})
    if result.matched_count == 0:
        raise HTTPException(status_code=409, detail="Business changed during this update. Refresh to see the latest confirmed state.")
    previous = {k: business.get(k) for k in update_data if k != "updated_at"}
    details = {"before": previous, "after": {k: v for k, v in update_data.items() if k != "updated_at"}}
    if reason:
        details["reason"] = reason
    await create_audit_log(business_id, user["id"], user["email"], "status_changed" if reason else "updated", "business", business_id, details)
    return sanitize_business_doc(await db.businesses.find_one({"id": business_id}, {"_id": 0}))

# Kept when a restaurant is deleted: money received and the activity trail are records, not the restaurant's data.
DELETE_BUSINESS_KEEPS = {"audit_logs", "billing_payments", "deleted_businesses", "users", "businesses", "counters"}

async def delete_pos_linked_business(snapshot: dict, user: dict, confirm_name: Optional[str], reason: Optional[str]) -> dict:
    """Remove a restaurant that has a POS account. The POS is told first that the account is cancelled, so nobody
    can sign in; then everything AdminCore holds for it is removed. The POS keeps its own copy of the data until
    it is purged there, and the tenant is written down so that can be done."""
    business_id = snapshot["id"]
    if (confirm_name or "").strip().lower() != (snapshot.get("name") or "").strip().lower():
        raise HTTPException(status_code=400, detail="Type the restaurant's name exactly to confirm deleting it")
    reason = require_reason(reason)
    sub = await db.subscriptions.find_one({"business_id": business_id}, {"_id": 0})
    if sub and saas_billing.pays_automatically(sub):
        raise HTTPException(status_code=409, detail={"code": "AUTO_PAY_ACTIVE", "message": "This restaurant pays automatically through Razorpay. Cancel its subscription first, so it is not charged again."})
    # Nothing is removed unless the POS has closed the account.
    await push_pos_tenant_state(business_id, "cancelled")
    now_ts = datetime.now(timezone.utc).isoformat()
    await db.deleted_businesses.insert_one({
        "id": business_id, "name": snapshot.get("name"), "slug": snapshot.get("slug"), "pos_external_id": snapshot.get("pos_external_id"),
        "pos_tenant_id": snapshot.get("pos_tenant_id"), "pos_owner_email": snapshot.get("pos_owner_email"), "reason": reason,
        "deleted_by": {"id": user["id"], "email": user["email"]}, "deleted_at": now_ts, "pos_purged": False})
    removed = {}
    for name in sorted(await db.list_collection_names()):
        if name in DELETE_BUSINESS_KEEPS:
            continue
        result = await db[name].delete_many({"business_id": business_id})
        if result.deleted_count:
            removed[name] = result.deleted_count
    await db.pos_profile_jobs.delete_many({"$or": [{"event.original_business_ids": business_id}, {"event.business_ids": business_id}]})
    people = await db.users.find({"business_ids": business_id}, {"_id": 0, "id": 1, "role": 1, "business_ids": 1}).to_list(500)
    removed_logins = 0
    for person in people:
        remaining = [bid for bid in person.get("business_ids", []) if bid != business_id]
        if remaining or is_platform_staff(person):
            await db.users.update_one({"id": person["id"]}, {"$set": {"business_ids": remaining, "updated_at": now_ts},
                                                              "$unset": {f"pos_links.{business_id}": ""}, "$inc": {"token_version": 1}})
        else:
            # This restaurant was the only place this person could sign in.
            await db.users.delete_one({"id": person["id"]})
            await db.user_mfa.delete_many({"user_id": person["id"]})
            removed_logins += 1
    await db.businesses.delete_one({"id": business_id})
    await create_audit_log(business_id, user["id"], user["email"], "deleted", "business", business_id, {
        "before": {k: snapshot.get(k) for k in ("name", "slug", "type", "plan", "status", "owner_id", "pos_tenant_id")},
        "reason": reason, "removed": removed, "removed_logins": removed_logins, "pos_state": "cancelled"})
    return {"message": "Restaurant deleted. Its POS account is closed.", "removed_logins": removed_logins, "pos_tenant_id": snapshot.get("pos_tenant_id")}

@business_router.delete("/{business_id}")
async def delete_business(business_id: str, request: Request, confirm_name: Optional[str] = Query(None, max_length=160), reason: Optional[str] = Query(None, max_length=300)):
    user = await get_current_user(request)
    if user["role"] != "platform_admin":
        raise HTTPException(status_code=403, detail="Only platform admins can delete businesses")
    snapshot = await db.businesses.find_one({"id": business_id}, {"_id": 0, "pos_owner_password": 0})
    if not snapshot:
        raise HTTPException(status_code=404, detail="Business not found")
    if snapshot.get("pos_external_id") and snapshot.get("pos_tenant_id"):
        return await delete_pos_linked_business(snapshot, user, confirm_name, reason)
    if snapshot.get("pos_external_id") or snapshot.get("pos_tenant_id") or snapshot.get("pos_synced"):
        raise HTTPException(status_code=409, detail="This business is only half connected to the POS. Use Retry POS Provision first, then delete it.")
    linked_user = await db.users.find_one({f"pos_links.{business_id}": {"$exists": True}}, {"_id": 1})
    if linked_user:
        raise HTTPException(status_code=409, detail="This business has linked POS users. Restore its POS mapping before deleting it.")
    pending_profile = await db.pos_profile_jobs.find_one({
        "status": {"$in": ["pending", "running", "retrying", "failed"]},
        "$or": [{"event.original_business_ids": business_id}, {"event.business_ids": business_id}],
    }, {"_id": 1})
    pending_provisioning = await db.pos_provisioning_jobs.find_one({"business_id": business_id, "status": {"$in": ["pending", "running", "retrying", "failed"]}}, {"_id": 1})
    if pending_profile or pending_provisioning:
        raise HTTPException(status_code=409, detail="Finish or reconcile this business's pending POS jobs before deleting it.")
    result = await db.businesses.delete_one({"id": business_id})
    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Business not found")
    await db.users.update_many({"business_ids": business_id}, {"$pull": {"business_ids": business_id}, "$inc": {"token_version": 1}})
    await db.clients.update_many({"business_ids": business_id}, {"$pull": {"business_ids": business_id}})
    await db.outlets.delete_many({"business_id": business_id})
    await db.business_modules.delete_many({"business_id": business_id})
    await db.feature_flags.delete_many({"business_id": business_id})
    await db.settings.delete_many({"business_id": business_id})
    await db.integrations.delete_many({"business_id": business_id})
    await create_audit_log(business_id, user["id"], user["email"], "deleted", "business", business_id, {"before": {k: snapshot.get(k) for k in ("name", "slug", "type", "plan", "status", "owner_id")}})
    return {"message": "Business deleted"}

FULFILLMENT_MODES = ("TABLE", "TOKEN", "PICKUP", "DELIVERY")


@business_router.get("/{business_id}/fulfillment-modes")
async def get_fulfillment_modes(business_id: str, request: Request):
    user = await get_current_user(request)
    require_platform_permission(user, "businesses.read")
    business = await validate_business_access(user, business_id)
    modes = business.get("fulfillment_modes") or dict.fromkeys(FULFILLMENT_MODES, True)
    applied = (business.get("pos_entitlements_applied") or {}).get("fulfillment_modes")
    return {"modes": modes, "version": business.get("fulfillment_modes_version", 0),
            "sync_status": "confirmed" if applied == modes else "pending" if business.get("fulfillment_modes") is not None else "default",
            "connected": bool(business.get("pos_external_id") and business.get("pos_tenant_id"))}


@business_router.put("/{business_id}/fulfillment-modes", status_code=202)
async def update_fulfillment_modes(business_id: str, request: Request):
    user = await get_current_user(request)
    require_platform_permission(user, "modules.write")
    business = await validate_business_access(user, business_id)
    if not business.get("pos_external_id") or not business.get("pos_tenant_id"):
        raise HTTPException(status_code=409, detail="Complete POS provisioning before changing billing modes")
    try:
        body = await request.json()
    except (ValueError, UnicodeDecodeError):
        raise HTTPException(status_code=422, detail="Provide a valid billing mode policy")
    modes = body.get("modes") if isinstance(body, dict) else None
    version = body.get("version") if isinstance(body, dict) else None
    if not isinstance(modes, dict) or set(modes) != set(FULFILLMENT_MODES) or any(type(v) is not bool for v in modes.values()):
        raise HTTPException(status_code=422, detail="Provide a boolean for TABLE, TOKEN, PICKUP and DELIVERY")
    if type(version) is not int or version < 0:
        raise HTTPException(status_code=422, detail="Provide the current billing mode version")
    result = await db.businesses.update_one({"id": business_id, "$or": [
        {"fulfillment_modes_version": version}, *([{"fulfillment_modes_version": {"$exists": False}}] if version == 0 else [])
    ]}, {"$set": {"fulfillment_modes": modes}, "$inc": {"fulfillment_modes_version": 1}})
    if not result.matched_count:
        raise HTTPException(status_code=409, detail="Billing modes changed. Reload before saving again")
    await create_audit_log(business_id, user["id"], user.get("email"), "updated", "billing_modes", business_id,
                           {"before": business.get("fulfillment_modes"), "after": modes})
    await pos_sync_worker.enqueue_snapshot("tenant-entitlements", business_id, priority=100)
    return await get_fulfillment_modes(business_id, request)


@business_router.get("/{business_id}/entitlements")
async def get_entitlements(business_id: str, request: Request):
    user = await get_current_user(request)
    await validate_business_access(user, business_id)
    entitlements = await get_business_entitlements(business_id)
    usage = {
        "outlets": await db.outlets.count_documents({"business_id": business_id, "status": "active"}),
        "users": await db.users.count_documents({"business_ids": business_id}),
        "modules": await db.business_modules.count_documents({"business_id": business_id, "enabled": True}),
        "integrations": await db.integrations.count_documents({"business_id": business_id}),
        "products": await db.products.count_documents({"business_id": business_id}),
        "qr_codes": await db.qr_codes.count_documents({"business_id": business_id}),
    }
    return {
        "plan": {"name": entitlements["plan"].get("name"), "slug": entitlements["plan"].get("slug"), "code": entitlements["plan"].get("code")} if entitlements.get("plan") else None,
        "subscription": entitlements.get("subscription"),
        "limits": entitlements.get("limits", {}),
        "usage": usage,
        "features": entitlements.get("features", {}),
        "modules_allowed": entitlements.get("modules_allowed", []),
        "modules_enabled": entitlements.get("modules_enabled", []),
        "effective_modules": entitlements.get("effective_modules", []),
        "sources": entitlements.get("sources", {}),
    }


# ===================================================================
# OUTLET ROUTES
# ===================================================================
outlet_router = APIRouter(prefix="/outlets", tags=["outlets"])

def outlet_sync_error(exc: HTTPException, operation: str) -> HTTPException:
    detail = exc.detail if isinstance(exc.detail, dict) else {}
    logger.warning("POS outlet %s failed: %s", operation, exc.detail)
    unauthorized = detail.get("status_code") in (401, 403)
    return HTTPException(status_code=502, detail={
        "code": "POS_BRIDGE_UNAUTHORIZED" if unauthorized else "POS_OUTLET_SYNC_FAILED",
        "message": ("AdminCore cannot authenticate with POS. Check the POS connection settings, then retry."
                    if unauthorized else f"Could not confirm the outlet {operation} with POS. Check the connection before retrying."),
    })

def require_source_edit_version(record, expected):
    if not POS_CORE_API_BASE_URL or not record.get("pos_external_id"):
        return
    current = (record.get("pos_metadata") or {}).get("updated_at")
    if not current:
        raise HTTPException(409, {"code": "POS_SOURCE_REFRESH_REQUIRED", "message": "Refresh this record from POS before editing it so its source version can be checked."})
    if not isinstance(expected, str) or expected != current:
        raise HTTPException(409, {"code": "POS_SOURCE_VERSION_CONFLICT", "message": "This record changed since it was loaded. Reload it before saving or deleting."})


@outlet_router.get("/business/{business_id}")
async def list_outlets(business_id: str, request: Request, response: Response = None, limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0), status: str = "all"):
    user = await get_current_user(request)
    await validate_business_access(user, business_id)
    if status not in {"all", "active", "inactive", "archived"}:
        raise HTTPException(422, "Invalid outlet status filter")
    await require_business_module_enabled(business_id, CORE_FEATURE_MODULES["outlets"])
    if await is_pos_connected_business(business_id):
        await cleanup_mismatched_pos_imports("outlets", business_id)
        job = await enqueue_pos_read_snapshot("outlets", business_id)
        if response is not None:
            response.headers["X-POS-Refresh-Status"] = job["status"]
    query = {"business_id": business_id, "deleted_at": None, "source_present": {"$ne": False}, "tenant_scope_status": {"$ne": "quarantined"}}
    if status != "all":
        query["status"] = status
    rows = await db.outlets.find(query, {"_id": 0}).sort([("created_at", 1), ("id", 1)]).skip(offset).to_list(limit)
    jobs = await db.pos_outlet_jobs.find({"_id": {"$in": [row["id"] for row in rows]}}, {"status": 1}).to_list(len(rows)) if rows else []
    states = {job["_id"]: job.get("status") for job in jobs}
    for row in rows:
        row["pos_command_status"] = states.get(row["id"])
    if response is not None:
        response.headers["X-Total-Count"] = str(await db.outlets.count_documents(query))
    return rows

@outlet_router.post("/business/{business_id}")
async def create_outlet(business_id: str, data: OutletCreate, request: Request):
    user = await get_current_user(request)
    if user["role"] not in ["platform_admin", "business_owner", "manager"]:
        raise HTTPException(status_code=403, detail="Insufficient permissions")
    await require_business_management(user, business_id)
    await require_business_module_enabled(business_id, CORE_FEATURE_MODULES["outlets"])
    request_hash = hashlib.sha256(json.dumps(data.model_dump(), sort_keys=True).encode()).hexdigest()
    outlet_id = str(ObjectId())
    if data.request_id:
        if not re.fullmatch(r"[A-Za-z0-9_-]{8,100}", data.request_id):
            raise HTTPException(400, "Invalid request identifier")
        outlet_id = hashlib.sha256(f"{business_id}:{data.request_id}".encode()).hexdigest()[:24]
        previous = await db.outlets.find_one({"id": outlet_id}, {"_id": 0})
        if previous:
            if previous.get("deleted_at") or previous.get("create_request_hash") != request_hash:
                raise HTTPException(409, "This outlet create request was already used with different details or is archived")
            return Response(content=json.dumps(previous), media_type="application/json", status_code=202 if previous.get("pos_sync_pending") else 200)
    await enforce_limit(business_id, "outlets.max", await db.outlets.count_documents({"business_id": business_id, "status": "active"}))
    status = (data.status or "active").lower()
    if status not in ["active", "inactive"]:
        raise HTTPException(status_code=400, detail="status must be active or inactive")
    business = await db.businesses.find_one({"id": business_id}, {"_id": 0, "pos_external_id": 1, "pos_tenant_id": 1})
    doc = {
        "id": outlet_id,
        "create_request_hash": request_hash,
        "business_id": business_id,
        "name": data.name,
        "code": (data.code or "").strip() or make_outlet_code("OUT"),
        "address": data.address,
        "manager_name": data.manager_name,
        "phone": data.phone,
        "status": status,
        "pos_business_id": (business or {}).get("pos_external_id") or business_id,
        "pos_tenant_id": (business or {}).get("pos_tenant_id") or f"admincore-{business_id}",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    if POS_CORE_API_BASE_URL:
        doc["pos_command"] = pos_outlet_commands.build_command(doc, "create", {}, user)
        doc["pos_sync_pending"] = True
    doc["_id"] = outlet_id
    try:
        await db.outlets.insert_one(doc)
    except DuplicateKeyError:
        previous = await db.outlets.find_one({"id": outlet_id}, {"_id": 0})
        if previous and previous.get("create_request_hash") == request_hash:
            return Response(content=json.dumps(previous), media_type="application/json", status_code=202 if previous.get("pos_sync_pending") else 200)
        raise HTTPException(409, "Outlet identity already exists") from None
    if POS_CORE_API_BASE_URL:
        await pos_outlet_commands.ensure_job(doc)
        doc.pop("_id", None)
        return Response(content=json.dumps(doc), media_type="application/json", status_code=202)
    await create_audit_log(business_id, user["id"], user["email"], "created", "outlet", doc["id"], {"name": data.name})
    return await db.outlets.find_one({"id": doc["id"]}, {"_id": 0})

@outlet_router.put("/{outlet_id}")
async def update_outlet(outlet_id: str, data: OutletUpdate, request: Request):
    user = await get_current_user(request)
    if user["role"] not in ["platform_admin", "business_owner", "manager"]:
        raise HTTPException(status_code=403, detail="Insufficient permissions")
    outlet = await db.outlets.find_one({"id": outlet_id}, {"_id": 0})
    if not outlet or outlet.get("deleted_at"):
        raise HTTPException(status_code=404, detail="Outlet not found")
    await require_business_management(user, outlet.get("business_id"))
    await require_business_module_enabled(outlet.get("business_id"), CORE_FEATURE_MODULES["outlets"])
    update_data = {k: v for k, v in data.model_dump().items() if v is not None}
    require_source_edit_version(outlet, update_data.pop("expected_updated_at", None))
    if "code" in update_data:
        update_data["code"] = (update_data["code"] or "").strip() or outlet.get("code") or make_outlet_code("OUT")
    if "status" in update_data:
        update_data["status"] = (update_data["status"] or "active").lower()
        if update_data["status"] not in ["active", "inactive"]:
            raise HTTPException(status_code=400, detail="status must be active or inactive")
    update_data["updated_at"] = datetime.now(timezone.utc).isoformat()
    if POS_CORE_API_BASE_URL:
        pending = await pos_outlet_commands.enqueue(outlet, "update", update_data, user)
        pending.pop("_id", None)
        return Response(content=json.dumps(pending), media_type="application/json", status_code=202)
    result = await db.outlets.update_one({"id": outlet_id}, {"$set": update_data})
    if result.matched_count == 0:
        raise HTTPException(status_code=404, detail="Outlet not found")
    outlet = await db.outlets.find_one({"id": outlet_id}, {"_id": 0})
    await create_audit_log(outlet["business_id"], user["id"], user["email"], "updated", "outlet", outlet_id, update_data)
    return outlet

@outlet_router.delete("/{outlet_id}")
async def delete_outlet(outlet_id: str, request: Request, expected_updated_at: Optional[str] = Query(None, max_length=64)):
    user = await get_current_user(request)
    outlet = await db.outlets.find_one({"id": outlet_id})
    if not outlet or outlet.get("deleted_at"):
        raise HTTPException(status_code=404, detail="Outlet not found")
    require_roles(user, "platform_admin", "business_owner", "manager")
    await require_business_management(user, outlet.get("business_id"))
    await require_business_module_enabled(outlet.get("business_id"), CORE_FEATURE_MODULES["outlets"])
    require_source_edit_version(outlet, expected_updated_at)
    if POS_CORE_API_BASE_URL:
        if not outlet.get("pos_external_id") and await pos_outlet_commands.discard_rejected_create(outlet):
            await create_audit_log(outlet["business_id"], user["id"], user["email"], "discarded", "outlet", outlet_id, {"rejected_create": True})
            return {"message": "Rejected outlet draft archived; no POS outlet was created"}
        await pos_outlet_commands.enqueue(outlet, "delete", {}, user)
        return Response(content=json.dumps({"message": "Outlet deletion queued; historical POS records are retained", "delete_pending": True}), media_type="application/json", status_code=202)
    await db.outlets.delete_one({"id": outlet_id})
    await create_audit_log(outlet["business_id"], user["id"], user["email"], "deleted", "outlet", outlet_id)
    return {"message": "Outlet deleted"}


@outlet_router.post("/{outlet_id}/retry-pos", status_code=202)
async def retry_outlet_command(outlet_id: str, request: Request):
    user = await get_current_user(request)
    require_roles(user, "platform_admin", "business_owner", "manager")
    outlet = await db.outlets.find_one({"id": outlet_id}, {"_id": 0})
    if not outlet or outlet.get("deleted_at"):
        raise HTTPException(404, "Outlet not found")
    await require_business_management(user, outlet.get("business_id"))
    await require_business_module_enabled(outlet.get("business_id"), CORE_FEATURE_MODULES["outlets"])
    if (outlet.get("pos_command") or {}).get("version") != 1:
        raise HTTPException(409, "This older outlet update needs a verified source mapping before retrying")
    result = await db.pos_outlet_jobs.update_one({"_id": outlet_id, "status": "failed"}, {"$set": {
        "status": "pending", "attempts": 0, "run_after": datetime.now(timezone.utc).isoformat(), "last_error": None}})
    if result.matched_count != 1:
        raise HTTPException(409, "No failed outlet command is available to retry")
    return {"status": "pending"}


@outlet_router.post("/{outlet_id}/link-pos")
async def link_outlet_source(outlet_id: str, data: ProductSourceLink, request: Request):
    return await link_pos_record_source("outlets", outlet_id, data, await get_current_user(request))


# ===================================================================
# PRODUCT ROUTES
# ===================================================================
product_router = APIRouter(prefix="/products", tags=["products"])

@product_router.get("")
async def list_products(
    request: Request,
    business_id: Optional[str] = Query(None),
    outlet_id: Optional[str] = Query(None),
    q: Optional[str] = Query(None),
    limit: int = Query(500, ge=1, le=500),
    offset: int = Query(0, ge=0),
    response: Response = None,
):
    user = await get_current_user(request)
    if business_id:
        await validate_business_access(user, business_id)
    await require_module_for_business_scope(user, business_id, CORE_FEATURE_MODULES["products"])
    query = await pos_read_filter(user, business_id, "products")
    query["deleted_at"] = None
    if outlet_id:
        query["outlet_id"] = outlet_id
    if q:
        query["name"] = {"$regex": re.escape(q), "$options": "i"}
    query["tenant_scope_status"] = {"$ne": "quarantined"}
    pos_connected = business_id and await is_pos_connected_business(business_id)
    if pos_connected:
        await cleanup_mismatched_pos_imports("products", business_id)
    if pos_connected:
        job = await enqueue_pos_read_snapshot("products", business_id)
        if response is not None:
            response.headers["X-POS-Refresh-Status"] = job["status"]
    limit = limit if isinstance(limit, int) else 500
    offset = offset if isinstance(offset, int) else 0
    cursor = db.products.find(query, {"_id": 0}).sort([("name", 1), ("id", 1)])
    if offset:
        cursor = cursor.skip(offset)
    products = await cursor.to_list(limit)
    jobs = await db.pos_product_jobs.find({"_id": {"$in": [product["id"] for product in products]}}, {"status": 1}).to_list(len(products)) if products else []
    states = {job["_id"]: job["status"] for job in jobs}
    for product in products:
        product["pos_command_status"] = "needs_reconciliation" if product.get("pos_sync_pending") and (product.get("pos_command") or {}).get("version") != 1 else states.get(product["id"])
    if response is not None:
        response.headers["X-Total-Count"] = str(await db.products.count_documents(query))
    return products

@product_router.post("")
async def create_product(data: ProductCreate, request: Request):
    user = await get_current_user(request)
    if user["role"] not in ["platform_admin", "business_owner", "manager"]:
        raise HTTPException(status_code=403, detail="Insufficient permissions")
    if not data.business_id:
        raise HTTPException(status_code=400, detail="business_id is required")
    await require_business_management(user, data.business_id)
    await require_business_module_enabled(data.business_id, CORE_FEATURE_MODULES["products"])
    await pos_read_filter(user, data.business_id, "products")
    request_hash = hashlib.sha256(json.dumps(data.model_dump(), sort_keys=True).encode()).hexdigest()
    product_id = str(ObjectId())
    if data.request_id:
        if not re.fullmatch(r"[A-Za-z0-9_-]{8,100}", data.request_id):
            raise HTTPException(400, "Invalid request identifier")
        product_id = hashlib.sha256(f"{data.business_id}:{data.request_id}".encode()).hexdigest()[:24]
        previous = await db.products.find_one({"id": product_id}, {"_id": 0})
        if previous:
            if previous.get("deleted_at"):
                raise HTTPException(409, "This create request completed previously and its product is now archived")
            if previous.get("create_request_hash") != request_hash:
                raise HTTPException(409, "This create request was already used with different product details")
            return Response(content=json.dumps(previous), media_type="application/json", status_code=202 if previous.get("pos_sync_pending") else 200)
    await enforce_limit(data.business_id, "products.max", await db.products.count_documents({"business_id": data.business_id}))
    now_ts = datetime.now(timezone.utc).isoformat()
    doc = {
        **data.model_dump(),
        "id": product_id,
        "create_request_hash": request_hash,
        "created_at": now_ts,
        "updated_at": now_ts,
    }
    if POS_CORE_API_BASE_URL:
        doc["pos_command"] = pos_product_commands.build_command(doc, "create", {}, user)
        doc["pos_sync_pending"] = True
    doc["_id"] = product_id
    if doc.get("external_id"):
        existing = await db.products.find_one({"source": doc.get("source"), "external_id": doc["external_id"]})
        if existing:
            raise HTTPException(status_code=400, detail="Product external_id already exists for this source")
    try:
        await db.products.insert_one(doc)
    except DuplicateKeyError:
        previous = await db.products.find_one({"id": product_id}, {"_id": 0})
        if previous and previous.get("create_request_hash") == request_hash:
            return Response(content=json.dumps(previous), media_type="application/json", status_code=202 if previous.get("pos_sync_pending") else 200)
        raise HTTPException(409, "Product identity already exists") from None
    if POS_CORE_API_BASE_URL:
        await pos_product_commands.ensure_job(doc)
        doc.pop("_id", None)
        return Response(content=json.dumps(doc), media_type="application/json", status_code=202)
    await create_audit_log(doc.get("business_id"), user["id"], user["email"], "created", "product", doc["id"], {"name": doc["name"]})
    return await db.products.find_one({"id": doc["id"]}, {"_id": 0})

@product_router.get("/{product_id}")
async def get_product(product_id: str, request: Request):
    user = await get_current_user(request)
    query = await pos_read_filter(user, None, "products")
    product = await db.products.find_one({"$and": [query, {"id": product_id}]}, {"_id": 0})
    if not product or product.get("deleted_at"):
        raise HTTPException(status_code=404, detail="Product not found")
    await validate_business_access(user, product.get("business_id"))
    await require_business_module_enabled(product.get("business_id"), CORE_FEATURE_MODULES["products"])
    await pos_read_filter(user, product.get("business_id"), "products")
    return product


@product_router.post("/{product_id}/retry-pos", status_code=202)
async def retry_product_command(product_id: str, request: Request):
    user = await get_current_user(request)
    require_roles(user, "platform_admin", "business_owner", "manager")
    product = await db.products.find_one({"id": product_id}, {"_id": 0})
    if not product:
        raise HTTPException(404, "Product not found")
    await require_business_management(user, product.get("business_id"))
    await pos_read_filter(user, product.get("business_id"), "products")
    if (product.get("pos_command") or {}).get("version") != 1:
        raise HTTPException(409, "This older update requires an explicit verified POS mapping before retrying")
    result = await db.pos_product_jobs.update_one({"_id": product_id, "status": "failed"}, {"$set": {"status": "pending", "attempts": 0, "run_after": datetime.now(timezone.utc).isoformat(), "last_error": None}})
    if not result.matched_count:
        raise HTTPException(409, "There is no failed product command to retry")
    return {"status": "pending"}


async def link_pos_record_source(resource, record_id, data, user):
    collection = db[resource]
    require_roles(user, "platform_admin")
    record = await collection.find_one({"id": record_id}, {"_id": 0})
    if not record:
        raise HTTPException(404, "Record not found")
    if record.get("deleted_at"):
        raise HTTPException(409, "Archived mappings require an explicit restoration review")
    if record.get("pos_sync_pending") and (record.get("pos_command") or {}).get("version") == 1:
        raise HTTPException(409, "Finish or resolve the pending POS command before changing its source mapping")
    business_id = record["business_id"]
    await validate_business_access(user, business_id)
    async with import_lease(db.pos_import_leases, business_id, resource):
        record = await collection.find_one({"id": record_id}, {"_id": 0})
        if not record or record.get("deleted_at") or (record.get("pos_sync_pending") and (record.get("pos_command") or {}).get("version") == 1):
            raise HTTPException(409, "The record changed before mapping review; reload it before continuing")
        rows = normalize_pos_bridge_rows(await pos_bridge_request(resource, {}, business_id=business_id))
        source = next((row for row in rows if str(row.get("id")) == data.source_id), None)
        if not source:
            raise HTTPException(404, "That record was not found in the verified POS business")
        await assert_pos_row_scope(resource, source, business_id)
        canonical = await collection.find_one({"business_id": business_id, "pos_external_id": data.source_id, "id": {"$ne": record_id}}, {"_id": 0})
        if canonical and (canonical.get("deleted_at") or (canonical.get("pos_sync_pending") and (canonical.get("pos_command") or {}).get("version") == 1)):
            raise HTTPException(409, "The source mapping is archived or has an unfinished command; resolve it before merging this duplicate")
        if canonical:
            if not data.archive_duplicate:
                raise HTTPException(409, {"code": "POS_SOURCE_ALREADY_LINKED", "canonical_id": canonical["id"], "message": "This source record already has an AdminCore record. Explicitly archive the local duplicate to retain that mapping."})
            changes = {"deleted_at": datetime.now(timezone.utc).isoformat(), "source_alias_to": canonical["id"], "pos_sync_pending": False}
        else:
            changes = {key: source[key] for key in (("name", "price", "stock", "category", "active") if resource == "products" else ("name", "code", "manager_name", "phone", "status")) if key in source}
            changes.update({"pos_external_id": data.source_id, "pos_business_id": pos_row_business_id(source),
                "pos_tenant_id": pos_row_tenant_id(source), "pos_metadata": source if resource == "products" else {key: source[key] for key in ("id", "updated_at", "name", "code", "status", "location", "manager_name", "phone") if key in source}, "pos_synced": True,
                "source_present": True, "pos_sync_pending": False, "pos_sync_error": None})
        if resource == "outlets" and not canonical:
            changes["address"] = source.get("address", source.get("location", ""))
        result = await collection.update_one({"id": record_id, "pos_command": record.get("pos_command"), "pos_sync_pending": record.get("pos_sync_pending")}, {"$set": changes})
        if result.matched_count != 1:
            raise HTTPException(409, "A new POS command was submitted during mapping review; the mapping was not changed")
        await create_audit_log(business_id, user["id"], user["email"], "source_mapping_reviewed", resource[:-1], record_id,
            {"reason": data.reason, "source_id": data.source_id, "canonical_id": (canonical or {}).get("id"), "archive_duplicate": data.archive_duplicate})
    return {"status": "linked", "canonical_id": (canonical or {}).get("id", record_id)}


@product_router.post("/{product_id}/link-pos")
async def link_product_source(product_id: str, data: ProductSourceLink, request: Request):
    return await link_pos_record_source("products", product_id, data, await get_current_user(request))

@product_router.put("/{product_id}")
async def update_product(product_id: str, data: ProductUpdate, request: Request):
    user = await get_current_user(request)
    if user["role"] not in ["platform_admin", "business_owner", "manager"]:
        raise HTTPException(status_code=403, detail="Insufficient permissions")
    product = await db.products.find_one({"id": product_id}, {"_id": 0})
    if not product:
        raise HTTPException(status_code=404, detail="Product not found")
    await require_business_management(user, product.get("business_id"))
    await pos_read_filter(user, product.get("business_id"), "products")
    await require_business_module_enabled(product.get("business_id"), CORE_FEATURE_MODULES["products"])
    update_data = {k: v for k, v in data.model_dump().items() if v is not None}
    require_source_edit_version(product, update_data.pop("expected_updated_at", None))
    if "business_id" in update_data:
        if update_data["business_id"] != product.get("business_id"):
            raise HTTPException(409, "Products cannot be moved between businesses. Create a separate product in the destination business.")
        await validate_business_access(user, update_data.get("business_id"))
        await require_business_module_enabled(update_data.get("business_id"), CORE_FEATURE_MODULES["products"])
    update_data["updated_at"] = datetime.now(timezone.utc).isoformat()
    if POS_CORE_API_BASE_URL:
        pending = await pos_product_commands.enqueue(product, "update", update_data, user)
        pending.pop("_id", None)
        return Response(content=json.dumps(pending), media_type="application/json", status_code=202)
    result = await db.products.update_one({"id": product_id}, {"$set": update_data})
    if result.matched_count == 0:
        raise HTTPException(status_code=404, detail="Product not found")
    product = await db.products.find_one({"id": product_id}, {"_id": 0})
    pos_push = None
    try:
        pos_push = await push_admin_product_to_pos(product)
    except HTTPException as exc:
        if POS_CORE_API_BASE_URL and product.get("business_id"):
            await db.products.update_one(
                {"id": product_id},
                {"$set": {
                    "pos_synced": False,
                    "pos_sync_pending": True,
                    "pos_sync_error": compact_bridge_error_detail(exc.detail),
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                }},
            )
            product = await db.products.find_one({"id": product_id}, {"_id": 0})
    await create_audit_log(product.get("business_id"), user["id"], user["email"], "updated", "product", product_id, {**update_data, "pos_pushed": bool(pos_push)})
    return product

@product_router.delete("/{product_id}")
async def delete_product(product_id: str, request: Request, expected_updated_at: Optional[str] = Query(None, max_length=64)):
    user = await get_current_user(request)
    if user["role"] not in ["platform_admin", "business_owner", "manager"]:
        raise HTTPException(status_code=403, detail="Insufficient permissions")
    product = await db.products.find_one({"id": product_id}, {"_id": 0})
    if not product:
        raise HTTPException(status_code=404, detail="Product not found")
    await require_business_management(user, product.get("business_id"))
    await pos_read_filter(user, product.get("business_id"), "products")
    await require_business_module_enabled(product.get("business_id"), CORE_FEATURE_MODULES["products"])
    require_source_edit_version(product, expected_updated_at)
    if POS_CORE_API_BASE_URL:
        await pos_product_commands.enqueue(product, "delete", {}, user)
        return Response(content=json.dumps({"message": "Deletion queued; the product remains unchanged until POS confirms it", "delete_pending": True}), media_type="application/json", status_code=202)
    try:
        await delete_admin_product_from_pos(product)
    except HTTPException as exc:
        if POS_CORE_API_BASE_URL and product.get("business_id"):
            await db.products.update_one(
                {"id": product_id},
                {"$set": {
                    "status": "inactive",
                    "active": False,
                    "pos_delete_pending": True,
                    "pos_sync_pending": True,
                    "pos_sync_error": compact_bridge_error_detail(exc.detail),
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                }},
            )
            await create_audit_log(product.get("business_id"), user["id"], user["email"], "delete_pending", "product", product_id, {"pos_sync_error": compact_bridge_error_detail(exc.detail)})
            return {"message": "Product marked inactive; POS delete will retry when sync is available", "delete_pending": True}
    await db.products.delete_one({"id": product_id})
    await create_audit_log(product.get("business_id"), user["id"], user["email"], "deleted", "product", product_id)
    return {"message": "Product deleted"}


# ===================================================================
# USER ROUTES
# ===================================================================
user_router = APIRouter(prefix="/users", tags=["users"])
USER_ROLES = list(ALL_ROLES)
# Changing any of these must end the account's existing sessions.
SESSION_REVOKING_FIELDS = ("password_hash", "email", "role", "status", "business_ids")
USER_STATUSES = ["active", "inactive"]

@user_router.get("")
async def list_users(request: Request, business_id: Optional[str] = Query(None)):
    user = await get_current_user(request)
    if business_id:
        await validate_business_access(user, business_id)
    await require_module_for_business_scope(user, business_id, CORE_FEATURE_MODULES["users"])
    if is_platform_staff(user):
        require_platform_permission(user, "users.read")
        query = {"business_ids": business_id, "role": {"$ne": "platform_admin"}} if business_id else {}
        if user["role"] != "platform_admin":
            # Only super admins can see or manage other platform accounts.
            query["role"] = {"$nin": list(PLATFORM_ROLES)}
    else:
        bid = business_id or (user.get("business_ids", [""])[0] if user.get("business_ids") else "")
        if not bid:
            return []
        business = await validate_business_access(user, bid)
        tenant_read_scope(user, bid, "staff-shifts", local_owner=(business or {}).get("owner_id") == user.get("id"), connected=bool((business or {}).get("pos_external_id")))
        query = {"business_ids": bid, "role": {"$nin": list(PLATFORM_ROLES)}}
    users = await db.users.find(query, {"_id": 0, "password_hash": 0}).to_list(200)
    jobs = await db.pos_profile_jobs.find({"_id": {"$in": [row["id"] for row in users]}},
                                          {"_id": 1, "status": 1, "run_after": 1, "last_error": 1}).to_list(200)
    status_by_user = {job["_id"]: job for job in jobs}
    visible_ids = set(user.get('business_ids') or [])
    managed_businesses = {}
    if not is_platform_staff(user) and users:
        docs = await db.businesses.find({'id': {'$in': list(visible_ids)}}, {'_id': 0}).to_list(len(visible_ids))
        managed_businesses = {doc['id']: doc for doc in docs}
    for row in users:
        job = status_by_user.get(row["id"], {})
        row["pos_update_status"] = job.get("status")
        row["pos_update_retry_at"] = job.get("run_after")
        row["pos_update_error"] = bridge_error_message(job["last_error"])[:300] if job.get("last_error") else ""
        if is_platform_staff(user):
            row['can_manage_account'] = has_platform_permission(user, 'users.write') and (user['role'] == 'platform_admin' or row.get('role') not in PLATFORM_ROLES)
        else:
            targets = row.get('business_ids') or []
            can_manage = bool(targets)
            for target in targets:
                business = managed_businesses.get(target)
                try:
                    if not business or business.get('status') == 'suspended' or management_role(user, target, local_owner=business.get('owner_id') == user.get('id')) != 'business_owner':
                        can_manage = False
                except HTTPException:
                    can_manage = False
            row['can_manage_account'] = can_manage
            row['shared_account'] = bool(set(targets) - visible_ids)
            row['business_ids'] = [target for target in targets if target in visible_ids]
            row['pos_links'] = {target: link for target, link in (row.get('pos_links') or {}).items() if target in visible_ids}
            if not can_manage:
                row['pos_update_error'] = 'An account update needs attention from an administrator with access to every assignment.' if row['pos_update_error'] else ''
    return users

async def start_pos_password_check(user_id: str, password: str) -> None:
    """After the queued change reaches the POS, sign in there with the typed password to prove it works.
    The check can never block or undo the save itself: any problem here is logged and skipped."""
    try:
        job = await db.pos_profile_jobs.find_one({"_id": user_id}, {"_id": 0, "event.operation_id": 1}) or {}
        operation_id = (job.get("event") or {}).get("operation_id")
        if not (operation_id and password and POS_CORE_API_BASE_URL):
            return
        email_service.keep_until_done(pos_password_check.check_after_sync(db, POS_CORE_API_BASE_URL, user_id, operation_id, password, logger))
    except Exception as exc:
        logger.warning("Could not start the POS password check for %s: %s", user_id, exc.__class__.__name__)


@user_router.post("")
async def create_user(data: UserCreate, request: Request, response: Response):
    user = await get_current_user(request)
    business_ids = list(dict.fromkeys(data.business_ids or []))
    if data.role in PLATFORM_ROLES and business_ids:
        raise HTTPException(400, 'Platform accounts cannot be assigned to customer businesses')
    if is_platform_staff(user):
        require_roles(user, 'platform_admin')
    elif not business_ids:
        raise HTTPException(403, 'Tenant users must belong to an authorized business')
    for business_id in business_ids:
        await require_business_management(user, business_id, target_role=data.role)
    email = data.email.lower().strip()
    if await db.users.find_one({"email": email}):
        raise HTTPException(status_code=400, detail="Email already exists")
    if data.role not in USER_ROLES:
        raise HTTPException(status_code=400, detail=f"role must be one of: {', '.join(USER_ROLES)}")
    if is_platform_staff(user) and not can_assign_role(user, data.role):
        raise HTTPException(status_code=403, detail="You cannot assign a role at or above your own authority")
    if len(data.password or "") < 8:
        raise HTTPException(status_code=400, detail="Password must be at least 8 characters")
    business_ids = list(dict.fromkeys(data.business_ids or []))
    await validate_client_business_ids(user, business_ids)
    for business_id in business_ids:
        await require_business_management(user, business_id, target_role=data.role)
        await require_business_module_enabled(business_id, CORE_FEATURE_MODULES["users"])
        await enforce_limit(business_id, "users.max", await db.users.count_documents({"business_ids": business_id}))
    user_id = str(ObjectId())
    doc = {"id": user_id, "email": email, "password_hash": hash_password(data.password), "name": data.name, "role": data.role, "business_ids": business_ids, "status": "active", "created_at": datetime.now(timezone.utc).isoformat(), "updated_at": datetime.now(timezone.utc).isoformat()}
    if POS_CORE_API_BASE_URL and business_ids:
        doc['pos_creation_pending'] = True
    await db.users.insert_one(doc)
    queued = False
    if POS_CORE_API_BASE_URL and business_ids:
        try:
            await pos_profile_updates.enqueue(doc, {}, data.password, user, operation="create")
            await start_pos_password_check(user_id, data.password)
            queued = True
            response.status_code = 202
        except Exception:
            # No POS request has run yet, so removing this incomplete local insert is safe.
            await db.users.delete_one({"id": user_id})
            raise
    biz_id = data.business_ids[0] if data.business_ids else None
    await create_audit_log(biz_id, user["id"], user["email"], "created", "user", user_id, {"email": email, "role": data.role, "pos_update_status": "pending" if queued else "not_configured"})
    created = await db.users.find_one({"id": user_id}, {"_id": 0, "password_hash": 0})
    if queued:
        created["pos_update_status"] = "pending"
    return created

@user_router.put("/{user_id}")
async def update_user(user_id: str, data: UserUpdate, request: Request, response: Response):
    user = await get_current_user(request)
    if is_platform_staff(user):
        require_platform_permission(user, 'users.write')
    else:
        require_record_owner_candidate(user, 'users.write')
    existing = await db.users.find_one({"id": user_id}, {"_id": 0})
    if not existing:
        raise HTTPException(status_code=404, detail="User not found")
    if user["role"] != "platform_admin" and (existing.get("role") in PLATFORM_ROLES | {"support_admin"} or not existing.get("business_ids")):
        raise HTTPException(status_code=403, detail="Only platform admins can edit platform accounts")
    update_data = {k: v for k, v in data.model_dump().items() if v is not None}
    if 'role' in update_data and ((existing.get('role') in PLATFORM_ROLES) != (update_data['role'] in PLATFORM_ROLES)):
        raise HTTPException(400, 'Platform and business identities are separate. Create a separate account for the other role type.')
    if existing.get('role') in PLATFORM_ROLES and update_data.get('business_ids', existing.get('business_ids', [])):
        raise HTTPException(400, 'Platform accounts cannot be assigned to customer businesses')
    original_sync_business_ids = await recover_business_assignments(db, existing, update_data, platform_admin=user["role"] == "platform_admin")
    if "email" in update_data:
        email = (update_data["email"] or "").strip().lower()
        if not email:
            raise HTTPException(status_code=400, detail="Email is required")
        duplicate = await db.users.find_one({"email": email, "id": {"$ne": user_id}})
        if duplicate:
            raise HTTPException(status_code=400, detail="Email already exists")
        update_data["email"] = email
    if "password" in update_data:
        password = update_data.pop("password")
        if password:
            if len(password) < 8:
                raise HTTPException(status_code=400, detail="Password must be at least 8 characters")
            update_data["password_hash"] = hash_password(password)
    if "role" in update_data:
        if update_data["role"] not in USER_ROLES:
            raise HTTPException(status_code=400, detail=f"role must be one of: {', '.join(USER_ROLES)}")
        if update_data["role"] != existing.get("role"):
            if user_id == user["id"]:
                raise HTTPException(status_code=400, detail="You cannot change your own role")
            if is_platform_staff(user) and not can_assign_role(user, update_data["role"]):
                raise HTTPException(status_code=403, detail="You cannot assign a role at or above your own authority")
    if update_data.get("status") == "inactive" and user_id == user["id"]:
        raise HTTPException(status_code=400, detail="You cannot deactivate your own account")
    if "status" in update_data:
        update_data["status"] = (update_data["status"] or "active").lower()
        if update_data["status"] not in USER_STATUSES:
            raise HTTPException(status_code=400, detail=f"status must be one of: {', '.join(USER_STATUSES)}")
    if "business_ids" in update_data:
        update_data["business_ids"] = list(dict.fromkeys(update_data["business_ids"] or []))
        if is_platform_staff(user) and user['role'] != 'platform_admin' and set(update_data['business_ids']) != set(existing.get('business_ids', [])):
            raise HTTPException(403, 'Only platform admins can change business assignments')
        await validate_client_business_ids(user, update_data["business_ids"])
        for business_id in update_data["business_ids"]:
            await require_business_management(user, business_id, owner_only=True, target_role=update_data.get("role"))
            await require_business_module_enabled(business_id, CORE_FEATURE_MODULES["users"])
    original_access_ids = original_sync_business_ids if user["role"] == "platform_admin" else existing.get("business_ids", [])
    await validate_business_access_many(user, original_access_ids)
    for business_id in original_access_ids:
        await require_business_management(user, business_id, owner_only=True, target_role=update_data.get("role"))
        await require_business_module_enabled(business_id, CORE_FEATURE_MODULES["users"])
    # Forms echo unchanged account fields. They must not overwrite a different
    # role/status held by this identity in another POS business.
    for field in list(update_data):
        unchanged = set(update_data[field] or []) == set(existing.get(field) or []) if field == 'business_ids' else update_data[field] == existing.get(field)
        if unchanged:
            update_data.pop(field)
    if not update_data:
        return {key: value for key, value in existing.items() if key not in {'_id', 'password_hash'}}
    update_data["updated_at"] = datetime.now(timezone.utc).isoformat()
    updated_user = {**existing, **update_data}
    if POS_CORE_API_BASE_URL and (updated_user.get("business_ids") or original_sync_business_ids):
        await pos_profile_updates.enqueue(existing, update_data, data.password, user, original_sync_business_ids=original_sync_business_ids)
        if "password_hash" in update_data:
            await start_pos_password_check(user_id, data.password)
        response.status_code = 202
        return {**{k: v for k, v in existing.items() if k not in {"_id", "password_hash"}}, "pos_update_status": "pending"}
    pos_push = []
    try:
        for target_business_id in updated_user.get("business_ids", []):
            pushed = await push_admin_user_to_pos(updated_user, data.password, target_business_id=target_business_id, previous_email=existing.get("email"))
            if pushed:
                pos_push.append(pushed)
    except HTTPException as exc:
        logger.warning("Could not push AdminCore user update to POS: %s", exc.detail)
        if POS_CORE_API_BASE_URL and updated_user.get("business_ids"):
            raise HTTPException(status_code=502, detail={"code": "POS_USER_UPDATE_FAILED", "message": "POS user update failed. The AdminCore profile was not saved; retry to finish any partial POS updates.", "cause": compact_bridge_error_detail(exc.detail)})
    local_update = {"$set": update_data}
    if any(field in update_data and update_data[field] != existing.get(field) for field in SESSION_REVOKING_FIELDS):
        local_update["$inc"] = {"token_version": 1}
    reducing_admin = existing.get('role') == 'platform_admin' and (update_data.get('role', existing['role']) != 'platform_admin' or update_data.get('status') == 'inactive')
    if reducing_admin:
        async with import_lease(db.pos_import_leases, 'platform', 'admin-identities'):
            fresh_actor = await get_current_user(request)
            require_roles(fresh_actor, 'platform_admin')
            if not await db.users.count_documents({'role': 'platform_admin', 'status': {'$nin': ['inactive', 'disabled']}, 'id': {'$ne': user_id}}):
                raise HTTPException(409, 'The last platform admin cannot be demoted or disabled')
            applied = await db.users.update_one({'id': user_id, 'role': 'platform_admin'}, local_update)
            if not applied.matched_count:
                raise HTTPException(409, 'The account changed during this update; refresh it')
    else:
        await db.users.update_one({"id": user_id}, local_update)
    if "email" in update_data:
        await db.businesses.update_many(
            {"id": {"$in": updated_user.get("business_ids", [])}, "pos_owner_email": existing.get("email")},
            {"$set": {"pos_owner_email": update_data["email"]}},
        )
    audit_changes = {k: v for k, v in update_data.items() if k != "password_hash"}
    await create_audit_log((update_data.get("business_ids") or existing.get("business_ids") or [None])[0], user["id"], user["email"], "updated", "user", user_id, {**audit_changes, "before": {k: existing.get(k) for k in audit_changes if k != "updated_at"}, "password_changed": "password_hash" in update_data, "pos_pushed": bool(pos_push)})
    return await db.users.find_one({"id": user_id}, {"_id": 0, "password_hash": 0})

@user_router.post("/{user_id}/sync-pos", status_code=202)
async def sync_user_to_pos(user_id: str, request: Request):
    user = await get_current_user(request)
    if is_platform_staff(user):
        require_platform_permission(user, 'users.write')
    elif user["role"] not in ["business_owner", "manager"]:
        raise HTTPException(status_code=403, detail="Insufficient permissions")
    target_user = await db.users.find_one({"id": user_id}, {"_id": 0, "password_hash": 0})
    if not target_user:
        raise HTTPException(status_code=404, detail="User not found")
    if not is_platform_staff(user):
        allowed_business_ids = set(user.get("business_ids", []))
        if not allowed_business_ids.intersection(set(target_user.get("business_ids", []))):
            raise HTTPException(status_code=403, detail="Access denied")
    recovered_changes = {}
    sync_business_ids = await recover_business_assignments(db, target_user, recovered_changes, platform_admin=user["role"] == "platform_admin")
    access_ids = sync_business_ids if user["role"] == "platform_admin" else target_user.get("business_ids", [])
    for business_id in access_ids:
        await require_business_management(user, business_id, owner_only=True)
        await require_business_module_enabled(business_id, CORE_FEATURE_MODULES["users"])
    job = await db.pos_profile_jobs.find_one({"_id": user_id}, {"status": 1, "event": 1})
    if job and job.get("status") in {"pending", "running", "retrying", "failed"}:
        if job.get('status') == 'failed':
            intent = job.get('event') or {}
            intended_changes = intent.get('changes') or {}
            if is_platform_staff(user):
                if intended_changes.get('role') and not can_assign_role(user, intended_changes['role']):
                    raise HTTPException(403, 'Your role cannot authorize the pending role change')
                if 'business_ids' in intended_changes and user['role'] != 'platform_admin':
                    raise HTTPException(403, 'Only platform admins can authorize pending business assignment changes')
            intent_targets = set(intent.get('business_ids') or []) | set(intent.get('original_sync_business_ids', intent.get('original_business_ids') or []))
            for target in intent_targets:
                await require_business_management(user, target, owner_only=True, target_role=intended_changes.get('role'))
                await require_business_module_enabled(target, CORE_FEATURE_MODULES['users'])
            # The original actor may have lost access during a partial delivery.
            # This explicit, authorized retry adopts delivery without changing the
            # original intent, command receipts or initiating audit identity.
            await create_audit_log((access_ids or [None])[0], user['id'], user['email'],
                'sync_retry_authorized', 'user', user_id, {'operation_id': job.get('event', {}).get('operation_id')})
            await db.pos_profile_jobs.update_one({"_id": user_id, "status": "failed", 'event.operation_id': job.get('event', {}).get('operation_id')},
                {"$set": {"status": "retrying", "attempts": 0, "run_after": datetime.now(timezone.utc).isoformat(),
                          'event.delivery_actor_id': user['id'], 'event.delivery_actor_email': user['email']}})
        return {"message": "POS profile update queued", "status": "retrying" if job.get("status") == "failed" else job["status"]}
    if not sync_business_ids:
        raise HTTPException(status_code=400, detail="User is not assigned to a POS-syncable business")
    if not POS_CORE_API_BASE_URL:
        raise HTTPException(status_code=503, detail="This AdminCore is not connected to a POS yet")
    result = await pos_profile_updates.enqueue(target_user, recovered_changes, None, user, operation="sync", original_sync_business_ids=sync_business_ids)
    return {"message": "POS profile update queued", **result}

@user_router.post("/{user_id}/mfa/reset")
async def reset_user_mfa(user_id: str, data: MfaReset, request: Request):
    user = await get_current_user(request)
    require_roles(user, "platform_admin")
    if user_id == user["id"]:
        raise HTTPException(status_code=400, detail="Use the disable flow for your own account")
    reason = require_reason(data.reason)
    target = await db.users.find_one({"id": user_id}, {"_id": 0, "email": 1, "name": 1})
    if not target:
        raise HTTPException(status_code=404, detail="User not found")
    await db.user_mfa.delete_one({"user_id": user_id})
    # Whoever held the old factor must sign in again.
    await db.users.update_one({"id": user_id}, {"$inc": {"token_version": 1}})
    await create_audit_log(None, user["id"], user["email"], "mfa_reset", "user", user_id, {"target": target.get("email"), "reason": reason})
    send_security_notice(target.get("email"), target.get("name"), "mfa_reset")
    return {"message": "Two-step login reset"}

@user_router.delete("/{user_id}")
async def delete_user(user_id: str, request: Request):
    user = await get_current_user(request)
    if is_platform_staff(user):
        require_platform_permission(user, 'users.write')
    else:
        require_record_owner_candidate(user, 'users.write')
    target = await db.users.find_one({"id": user_id}, {"_id": 0})
    if not target:
        raise HTTPException(status_code=404, detail="User not found")
    if user_id == user["id"]:
        raise HTTPException(status_code=400, detail="You cannot delete your own account")
    if user["role"] != "platform_admin" and (target.get("role") in PLATFORM_ROLES | {"support_admin"} or not target.get("business_ids")):
        raise HTTPException(status_code=403, detail="Only platform admins can delete platform accounts")
    if target.get("role") == "platform_admin" and await db.users.count_documents({"role": "platform_admin", "status": {"$nin": ["inactive", "disabled"]}, "id": {"$ne": user_id}}) == 0:
        raise HTTPException(status_code=409, detail="The last platform admin cannot be deleted")
    await validate_business_access_many(user, target.get("business_ids", []))
    for business_id in target.get("business_ids", []):
        await require_business_management(user, business_id, owner_only=True)
        await require_business_module_enabled(business_id, CORE_FEATURE_MODULES["users"])
    if POS_CORE_API_BASE_URL and target.get('business_ids'):
        await pos_profile_updates.enqueue(target, {'status': 'inactive'}, None, user)
        return JSONResponse({'message': 'User deactivation queued; historical records are retained', 'status': 'pending'}, status_code=202)
    if target.get('pos_links'):
        raise HTTPException(409, 'Repair this user’s business assignments before deactivation; its POS account is still linked')
    if target.get('role') == 'platform_admin':
        async with import_lease(db.pos_import_leases, 'platform', 'admin-identities'):
            require_roles(await get_current_user(request), 'platform_admin')
            if not await db.users.count_documents({'role': 'platform_admin', 'status': {'$nin': ['inactive', 'disabled']}, 'id': {'$ne': user_id}}):
                raise HTTPException(409, 'The last platform admin cannot be deleted')
            result = await db.users.delete_one({'id': user_id, 'role': 'platform_admin'})
    else:
        result = await db.users.delete_one({"id": user_id})
    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="User not found")
    await create_audit_log((target.get("business_ids") or [None])[0], user["id"], user["email"], "deleted", "user", user_id, {"before": {"email": target.get("email"), "role": target.get("role")}})
    return {"message": "User deleted"}


# ===================================================================
# SUBSCRIPTION ROUTES
# ===================================================================
subscription_router = APIRouter(prefix="/subscriptions", tags=["subscriptions"])

@subscription_router.get("")
async def list_subscriptions(request: Request, business_id: Optional[str] = Query(None)):
    user = await get_current_user(request)
    require_platform_permission(user, "subscriptions.read")
    query = {"business_id": business_id} if business_id else {}
    subs = await db.subscriptions.find(query, {"_id": 0}).to_list(200)
    for sub in subs:
        biz = await db.businesses.find_one({"id": sub["business_id"]}, {"_id": 0, "name": 1, "slug": 1})
        plan = await db.plans.find_one({"id": sub.get("plan_id")}, {"_id": 0, "name": 1, "slug": 1, "pricing": 1})
        sub["business_name"] = biz["name"] if biz else "Unknown"
        sub["business_slug"] = biz.get("slug", "") if biz else ""
        sub["plan_name"] = plan["name"] if plan else "Unknown"
        sub["plan_slug"] = plan.get("slug", "") if plan else ""
        sub["plan_pricing"] = plan.get("pricing", {}) if plan else {}
        sub["auto_pay"] = saas_billing.pays_automatically(sub)
    return subs

async def record_subscription_event(business_id: str, event_type: str, user: dict, details: dict | None = None):
    await db.subscription_events.insert_one({
        "id": str(ObjectId()),
        "business_id": business_id,
        "event_type": event_type,
        "details": details or {},
        "created_by": user["id"],
        "created_at": datetime.now(timezone.utc).isoformat(),
    })

@subscription_router.get("/business/{business_id}")
async def get_business_subscription(business_id: str, request: Request):
    user = await get_current_user(request)
    await validate_business_access(user, business_id)
    sub = await db.subscriptions.find_one({"business_id": business_id}, {"_id": 0})
    if not sub:
        raise HTTPException(status_code=404, detail="No subscription found")
    plan = await db.plans.find_one({"id": sub.get("plan_id")}, {"_id": 0})
    sub["plan"] = plan
    return sub

@subscription_router.post("")
async def create_subscription(data: SubscriptionCreate, request: Request):
    user = await get_current_user(request)
    # Plans and subscription state are commercial decisions: customers cannot grant them to themselves.
    require_platform_permission(user, "subscriptions.write")
    if data.status not in SUBSCRIPTION_STATUSES:
        raise HTTPException(status_code=400, detail=f"status must be one of: {', '.join(SUBSCRIPTION_STATUSES)}")
    await validate_business_access(user, data.business_id)
    plan = await db.plans.find_one({"id": data.plan_id}, {"_id": 0})
    if not plan:
        raise HTTPException(status_code=404, detail="Plan not found")
    existing = await db.subscriptions.find_one({"business_id": data.business_id})
    if existing:
        raise HTTPException(status_code=400, detail="Business already has a subscription. Update it instead.")
    if data.billing_cycle not in subscription_dates.CYCLE_MONTHS:
        raise HTTPException(status_code=400, detail="billing_cycle must be monthly or yearly")
    now_ts = datetime.now(timezone.utc)
    # Pay before access: nothing starts until the first payment. The POS is told "suspended" and what is owed is kept.
    hold = access_policy.enabled() and data.status in subscription_dates.TRIAL_STATUSES + ("active",)
    awaiting = access_policy.awaiting_for(plan, data.status, data.billing_cycle) if hold else None
    status = access_policy.PENDING if hold else data.status
    trial_end = subscription_dates.trial_end_for(plan, now_ts) if status in subscription_dates.TRIAL_STATUSES else None
    period_end = None if hold else subscription_dates.first_period_end(plan, data.billing_cycle, now_ts)
    linked_before = await business_linked_to_pos(data.business_id)
    # The POS enforces the plan, so it must accept the plan and status before AdminCore records them.
    await push_admin_plan_to_pos(data.business_id, status, trial_end or period_end, plan["slug"])
    doc = {"id": str(ObjectId()), "business_id": data.business_id, "plan_id": data.plan_id, "plan_slug": plan["slug"], "status": status, "awaiting_payment": awaiting, "billing_cycle": data.billing_cycle, "current_period_start": now_ts.isoformat(), "current_period_end": period_end, "trial_start": now_ts.isoformat() if trial_end else None, "trial_end": trial_end, "cancelled_at": None, "billing_provider": None, "billing_provider_id": None, "metadata": {}, "created_at": now_ts.isoformat(), "updated_at": now_ts.isoformat()}
    await db.subscriptions.insert_one(doc)
    await db.businesses.update_one({"id": data.business_id}, {"$set": {"plan": plan["slug"]}})
    if not linked_before and await business_linked_to_pos(data.business_id):
        # The POS account finished being set up while this was being saved, so the push above reached nothing.
        await push_admin_plan_to_pos(data.business_id, status, trial_end or period_end, plan["slug"])
    event_type = "AWAITING_PAYMENT" if hold else "TRIAL_STARTED" if status in ["trial", "trialing"] else "SUBSCRIPTION_CREATED"
    await record_subscription_event(data.business_id, event_type, user, {"plan_id": data.plan_id, "status": status, **({"awaiting_payment": awaiting} if hold else {})})
    await create_audit_log(data.business_id, user["id"], user["email"], "created", "subscription", doc["id"], {"plan": plan["name"], "status": status})
    return {k: v for k, v in doc.items() if k != "_id"}

@subscription_router.put("/{sub_id}")
async def update_subscription(sub_id: str, data: SubscriptionUpdate, request: Request):
    user = await get_current_user(request)
    require_platform_permission(user, "subscriptions.write")
    sub = await db.subscriptions.find_one({"id": sub_id})
    if not sub:
        raise HTTPException(status_code=404, detail="Subscription not found")
    await validate_business_access(user, sub.get("business_id"))
    update_data = {k: v for k, v in data.model_dump().items() if v is not None and k != "reason"}
    if "status" in update_data and update_data["status"] not in SUBSCRIPTION_STATUSES:
        raise HTTPException(status_code=400, detail=f"status must be one of: {', '.join(SUBSCRIPTION_STATUSES)}")
    plan = None
    if "plan_id" in update_data:
        plan = await db.plans.find_one({"id": update_data["plan_id"]}, {"_id": 0})
        if not plan:
            raise HTTPException(status_code=404, detail="Plan not found")
    status_changed = "status" in update_data and update_data["status"] != sub.get("status")
    plan_changed = plan is not None and plan["id"] != sub.get("plan_id")
    cycle_changed = "billing_cycle" in update_data and update_data["billing_cycle"] != sub.get("billing_cycle")
    ending = status_changed and update_data["status"] in ("cancelled", "expired")
    if (plan_changed or cycle_changed) and not ending and saas_billing.pays_automatically(sub):
        # Razorpay would keep charging the old price. A payment link moves them over once the new price is paid.
        raise HTTPException(status_code=409, detail={"code": "PAYMENT_LINK_REQUIRED", "message":
                            "This customer pays automatically. Send a payment link for the new plan from \"Change a plan\", or cancel the subscription first."})
    for field in ("current_period_end", "trial_end"):
        if field in update_data:
            try:
                update_data[field] = subscription_dates.parse(update_data[field]).isoformat()
            except (TypeError, ValueError):
                raise HTTPException(status_code=400, detail=f"{field} must be a date")
    new_status = update_data.get("status", sub.get("status"))
    period_end = subscription_dates.pos_period_end(new_status, {**sub, **update_data})
    dates_changed = any(field in update_data and update_data[field] != sub.get(field) for field in ("current_period_end", "trial_end"))
    if status_changed and sub.get("status") == access_policy.PENDING:
        update_data["awaiting_payment"] = None  # staff opened or closed it by hand: nothing is being waited for any more
    if ending:
        await stop_automatic_payment(sub)
        update_data.update(pending_checkout=None, billing_provider_id=None)
    elif status_changed and sub.get("status") == "cancelled":
        update_data["billing_provider_id"] = None  # switched back on by hand; the old automatic payment stays ended
    # Tell the customer application first; only record what the POS actually accepted.
    if plan_changed:
        await push_admin_plan_to_pos(sub["business_id"], update_data.get("status", sub.get("status")), period_end, plan["slug"])
    elif status_changed or dates_changed:
        await push_subscription_status_to_pos(sub["business_id"], new_status, period_end)
    if plan is not None:
        update_data["plan_slug"] = plan["slug"]
        await db.businesses.update_one({"id": sub["business_id"]}, {"$set": {"plan": plan["slug"]}})
        await record_subscription_event(sub["business_id"], "PLAN_CHANGED", user, {"from_plan_id": sub.get("plan_id"), "to_plan_id": update_data["plan_id"]})
    if "status" in update_data and update_data["status"] != sub.get("status"):
        await record_subscription_event(sub["business_id"], f"SUBSCRIPTION_{update_data['status'].upper()}", user, {"from_status": sub.get("status"), "to_status": update_data["status"]})
    update_data["updated_at"] = datetime.now(timezone.utc).isoformat()
    await db.subscriptions.update_one({"id": sub_id}, {"$set": update_data})
    await create_audit_log(sub["business_id"], user["id"], user["email"], "updated", "subscription", sub_id, {**update_data, "before": {k: sub.get(k) for k in update_data if k != "updated_at"}, "reason": (data.reason or "").strip() or None})
    return await db.subscriptions.find_one({"id": sub_id}, {"_id": 0})

def paid_period_remaining(sub: dict) -> bool:
    """A paid subscription with time left that the customer has already paid for."""
    end = sub.get("current_period_end")
    return sub.get("status") in ("active", "renewal", "past_due") and bool(end) and end > datetime.now(timezone.utc).isoformat()


@subscription_router.post("/{sub_id}/cancel")
async def cancel_subscription(sub_id: str, request: Request, when: str = Query("period_end", pattern="^(period_end|now)$")):
    """Default: no further charges, and the business keeps working until the paid period ends (as the refund policy
    promises). when=now ends it immediately."""
    user = await get_current_user(request)
    require_platform_permission(user, "subscriptions.write")
    sub = await db.subscriptions.find_one({"id": sub_id})
    if not sub:
        raise HTTPException(status_code=404, detail="Subscription not found")
    await validate_business_access(user, sub.get("business_id"))
    if sub.get("status") == "cancelled":
        return {"message": "Subscription already cancelled"}
    now_ts = datetime.now(timezone.utc).isoformat()
    if when == "period_end" and paid_period_remaining(sub):
        await stop_automatic_payment(sub, at_period_end=True)
        await db.subscriptions.update_one({"id": sub_id}, {"$set": {"cancel_at_period_end": True, "pending_checkout": None, "updated_at": now_ts}})
        await record_subscription_event(sub["business_id"], "CANCELLATION_SCHEDULED", user, {"ends_at": sub.get("current_period_end")})
        await create_audit_log(sub["business_id"], user["id"], user["email"], "cancellation_scheduled", "subscription", sub_id,
                               {"ends_at": sub.get("current_period_end")})
        return {"message": "No further charges. The business keeps working until the paid period ends.",
                "scheduled": True, "ends_at": sub.get("current_period_end")}
    await stop_automatic_payment(sub)
    await push_subscription_status_to_pos(sub["business_id"], "cancelled", sub.get("current_period_end"))
    await db.subscriptions.update_one({"id": sub_id}, {"$set": {"status": "cancelled", "cancelled_at": now_ts, "pending_checkout": None, "billing_provider_id": None, "updated_at": now_ts}})
    await record_subscription_event(sub["business_id"], "SUBSCRIPTION_CANCELLED", user, {})
    await create_audit_log(sub["business_id"], user["id"], user["email"], "cancelled", "subscription", sub_id, {"before": {"status": sub.get("status")}})
    return {"message": "Subscription cancelled", "scheduled": False}


@subscription_router.post("/{sub_id}/extend-trial")
async def extend_trial(sub_id: str, data: TrialExtension, request: Request):
    """Give a business more trial days. Counted from the current trial end, or from today if it already ended."""
    user = await get_current_user(request)
    require_platform_permission(user, "subscriptions.write")
    sub = await db.subscriptions.find_one({"id": sub_id}, {"_id": 0})
    if not sub:
        raise HTTPException(status_code=404, detail="Subscription not found")
    await validate_business_access(user, sub.get("business_id"))
    was_expired_trial = sub.get("status") == "expired" and bool(sub.get("trial_end")) and not sub.get("billing_provider_id")
    if sub.get("status") not in subscription_dates.TRIAL_STATUSES and not was_expired_trial:
        raise HTTPException(status_code=409, detail={"code": "NOT_A_TRIAL", "message": "Only a trial (or a trial that has just ended) can be extended. Record a payment instead."})
    now_ts = datetime.now(timezone.utc)
    new_end = subscription_dates.extended_trial_end(sub, data.days, now_ts)
    await push_subscription_status_to_pos(sub["business_id"], "trial", new_end)
    update = {"status": "trial", "trial_end": new_end, "updated_at": now_ts.isoformat()}
    await db.subscriptions.update_one({"id": sub_id}, {"$set": update})
    details = {"from_trial_end": sub.get("trial_end"), "to_trial_end": new_end, "days": data.days, "reason": data.reason.strip() or None}
    await record_subscription_event(sub["business_id"], "TRIAL_EXTENDED", user, details)
    await create_audit_log(sub["business_id"], user["id"], user["email"], "trial_extended", "subscription", sub_id, details)
    return await db.subscriptions.find_one({"id": sub_id}, {"_id": 0})


FREE_ACCESS_FROM = (access_policy.PENDING, "expired", "past_due")

@subscription_router.post("/{sub_id}/grant-access")
async def grant_free_access(sub_id: str, data: FreeAccessGrant, request: Request):
    """Taskoora staff open a restaurant's POS without a payment: a trial, or the plan itself free for some days.
    For a business waiting for its first payment, or one whose trial or paid time has run out."""
    user = await get_current_user(request)
    require_platform_permission(user, "subscriptions.write")
    sub = await db.subscriptions.find_one({"id": sub_id}, {"_id": 0})
    if not sub:
        raise HTTPException(status_code=404, detail="Subscription not found")
    await validate_business_access(user, sub.get("business_id"))
    if data.kind not in ("trial", "complimentary"):
        raise HTTPException(status_code=400, detail="kind must be trial or complimentary")
    reason = require_reason(data.reason)
    if saas_billing.pays_automatically(sub):
        raise HTTPException(status_code=409, detail={"code": "AUTO_PAY_ACTIVE", "message": "This customer pays automatically through Razorpay. Cancel that first if they should have free access."})
    if sub.get("status") not in FREE_ACCESS_FROM:
        raise HTTPException(status_code=409, detail={"code": "ALREADY_HAS_ACCESS", "message": "This business already has access. To give more time, extend its trial or change its paid-until date."})
    plan = await db.plans.find_one({"id": sub.get("plan_id")}, {"_id": 0})
    if not plan:
        raise HTTPException(status_code=400, detail="This subscription has no plan. Change its plan first.")
    now_ts = datetime.now(timezone.utc)
    until = (now_ts + timedelta(days=data.days)).isoformat()
    cycle = sub.get("billing_cycle") or "monthly"
    if subscription_dates.is_free_plan(plan):
        # The Free plan has nothing to renew, so it simply opens and never lapses.
        kind, new_status, trial_end, period_end, until = "complimentary", "active", None, None, None
    elif data.kind == "trial":
        kind, new_status, trial_end, period_end = "trial", "trial", until, subscription_dates.first_period_end(plan, cycle, now_ts)
    else:
        kind, new_status, trial_end, period_end = "complimentary", "active", None, until
    # The POS must accept the state first; nothing is recorded if it does not.
    await push_admin_plan_to_pos(sub["business_id"], new_status, trial_end or period_end, plan["slug"])
    grant = {"kind": kind, "days": data.days if until else None, "until": until, "reason": reason,
             "granted_by": {"id": user["id"], "email": user["email"]}, "granted_at": now_ts.isoformat()}
    update = {"status": new_status, "awaiting_payment": None, "free_access": grant, "trial_end": trial_end,
              "current_period_start": now_ts.isoformat(), "current_period_end": period_end,
              "cancel_at_period_end": False, "cancelled_at": None, "updated_at": now_ts.isoformat()}
    if trial_end:
        update["trial_start"] = now_ts.isoformat()
    await db.subscriptions.update_one({"id": sub_id}, {"$set": update})
    details = {"kind": kind, "days": grant["days"], "until": until, "reason": reason, "from_status": sub.get("status")}
    await record_subscription_event(sub["business_id"], "FREE_ACCESS_GRANTED", user, details)
    await create_audit_log(sub["business_id"], user["id"], user["email"], "free_access_granted", "subscription", sub_id, details)
    return await db.subscriptions.find_one({"id": sub_id}, {"_id": 0})


async def next_receipt_number(now_ts: datetime) -> str:
    year = subscription_dates.financial_year(now_ts)
    row = await db.counters.find_one_and_update({"_id": f"receipt-{year}"}, {"$inc": {"seq": 1}}, upsert=True,
                                                return_document=ReturnDocument.AFTER)
    return subscription_dates.receipt_number(year, int(row["seq"]))


@subscription_router.post("/{sub_id}/payments")
async def record_manual_payment(sub_id: str, data: ManualPaymentCreate, request: Request):
    """Record money received outside Razorpay. It moves the paid-until date forward (or starts the paid plan),
    tells the POS, and issues a receipt number. Not for customers on automatic payments: Razorpay records theirs."""
    user = await get_current_user(request)
    require_platform_permission(user, "subscriptions.write")
    sub = await db.subscriptions.find_one({"id": sub_id}, {"_id": 0})
    if not sub:
        raise HTTPException(status_code=404, detail="Subscription not found")
    await validate_business_access(user, sub.get("business_id"))
    if saas_billing.pays_automatically(sub):
        raise HTTPException(status_code=409, detail={"code": "AUTO_PAY_ACTIVE", "message": "This customer pays automatically through Razorpay, so their payments are recorded by themselves."})
    method = (data.method or "").strip().lower()
    if method not in subscription_dates.PAYMENT_METHODS:
        raise HTTPException(status_code=400, detail=f"method must be one of: {', '.join(subscription_dates.PAYMENT_METHODS)}")
    cycle = data.billing_cycle or sub.get("billing_cycle") or "monthly"
    if cycle not in subscription_dates.CYCLE_MONTHS:
        raise HTTPException(status_code=400, detail="billing_cycle must be monthly or yearly")
    plan = await db.plans.find_one({"id": data.plan_id or sub.get("plan_id")}, {"_id": 0})
    if not plan:
        raise HTTPException(status_code=400, detail="Choose the plan this payment is for")
    if data.purpose not in (None, "access_fee", "plan"):
        raise HTTPException(status_code=400, detail="purpose must be access_fee or plan")
    # The small payment that opens a trial or demo for a business still waiting for its first payment.
    access_fee = access_policy.is_access_fee(sub, data.purpose) and plan["id"] == sub.get("plan_id")
    if access_fee and data.amount < access_policy.trial_fee():
        raise HTTPException(status_code=400, detail=f"The payment that starts a trial or demo is ₹{access_policy.trial_fee()}")
    if subscription_dates.is_free_plan(plan) and not access_fee:
        raise HTTPException(status_code=400, detail="The Free plan has nothing to pay for")
    reference = data.reference.strip()
    if reference and await db.billing_payments.find_one({"business_id": sub["business_id"], "reference": reference}, {"_id": 1}):
        raise HTTPException(status_code=409, detail={"code": "DUPLICATE_REFERENCE", "message": f"A payment with reference {reference} is already recorded for this business."})
    now_ts = datetime.now(timezone.utc)
    try:
        paid_at = subscription_dates.parse(data.paid_on) or now_ts
    except ValueError:
        raise HTTPException(status_code=400, detail="paid_on must be a date")
    if paid_at > now_ts + timedelta(days=1) or paid_at < now_ts - timedelta(days=366):
        raise HTTPException(status_code=400, detail="paid_on must be within the last year and not in the future")
    same_plan = plan["id"] == sub.get("plan_id") and cycle == sub.get("billing_cycle")
    period_start, period_end = subscription_dates.paid_period(sub, cycle, paid_at, same_plan)
    new_status, trial_end = "active", None
    if access_fee:
        # A trial runs its usual length from today; a Free demo simply opens. Neither is a paid month.
        period_start = now_ts.isoformat()
        period_end = subscription_dates.first_period_end(plan, cycle, now_ts)
        if (sub.get("awaiting_payment") or {}).get("kind") == "trial":
            new_status, trial_end = "trial", subscription_dates.trial_end_for(plan, now_ts)
    # Two saves at the same moment (a double click, or two staff) must not record the payment twice and add
    # two paid periods. The first claims the subscription for a few seconds; the second is told to wait.
    claim = await db.subscriptions.update_one(
        {"id": sub_id, "$or": [{"payment_in_progress_until": {"$exists": False}}, {"payment_in_progress_until": {"$lt": now_ts.isoformat()}}]},
        {"$set": {"payment_in_progress_until": (now_ts + timedelta(seconds=45)).isoformat()}})
    if not claim.modified_count:
        raise HTTPException(status_code=409, detail={"code": "PAYMENT_IN_PROGRESS", "message": "A payment for this subscription is being saved right now. Wait a few seconds, then check the payment list before trying again."})
    try:
        # The POS must accept the paid plan and date first; nothing is recorded if it does not.
        await push_admin_plan_to_pos(sub["business_id"], new_status, trial_end or period_end, plan["slug"])
        receipt = await next_receipt_number(now_ts)
        payment = {
            "id": uuid.uuid4().hex, "payment_id": receipt, "receipt_number": receipt, "source": "manual",
            "business_id": sub["business_id"], "subscription_id": sub_id, "plan_id": plan["id"], "plan_slug": plan["slug"], "plan_name": plan.get("name"),
            "billing_cycle": cycle, "amount": round(float(data.amount), 2), "currency": "INR", "status": "captured", "method": method,
            "reference": reference or None, "paid_on": paid_at.isoformat(), "period_start": period_start, "period_end": trial_end or period_end,
            "purpose": "access_fee" if access_fee else "plan",
            "note": data.note.strip() or None, "recorded_by": {"id": user["id"], "email": user["email"]}, "created_at": now_ts.isoformat(),
        }
        try:
            await db.billing_payments.insert_one(dict(payment))
        except DuplicateKeyError:
            raise HTTPException(status_code=409, detail={"code": "DUPLICATE_REFERENCE", "message": f"A payment with reference {reference} is already recorded for this business."})
        update = {"status": new_status, "plan_id": plan["id"], "plan_slug": plan["slug"], "billing_cycle": cycle,
                  "current_period_start": period_start, "current_period_end": period_end, "trial_end": trial_end,
                  "awaiting_payment": None,
                  "cancel_at_period_end": False, "cancelled_at": None, "updated_at": now_ts.isoformat()}
        if trial_end:
            update["trial_start"] = now_ts.isoformat()
        await db.subscriptions.update_one({"id": sub_id}, {"$set": update, "$unset": {"payment_in_progress_until": ""}})
    except BaseException:
        # Nothing was recorded: let the next attempt through straight away.
        await db.subscriptions.update_one({"id": sub_id}, {"$unset": {"payment_in_progress_until": ""}})
        raise
    await db.businesses.update_one({"id": sub["business_id"]}, {"$set": {"plan": plan["slug"]}})
    details = {"receipt_number": receipt, "amount": payment["amount"], "method": method, "reference": payment["reference"],
               "plan": plan["slug"], "billing_cycle": cycle, "period_end": trial_end or period_end, "from_status": sub.get("status"),
               "to_status": new_status, "purpose": payment["purpose"]}
    await record_subscription_event(sub["business_id"], "PAYMENT_RECORDED", user, details)
    if trial_end:
        await record_subscription_event(sub["business_id"], "TRIAL_STARTED", user, {"plan_id": plan["id"], "trial_end": trial_end})
    await create_audit_log(sub["business_id"], user["id"], user["email"], "payment_recorded", "subscription", sub_id, details)
    receipt_to = None
    if email_service.configured():
        receipt_to, _ = await billing_emails.owner_email_for(db, sub["business_id"])
        if receipt_to:
            # Sent in the background so a slow mail server never holds up the person recording the payment.
            email_service.keep_until_done(billing_emails.send_payment_receipt(db, sub["business_id"], dict(payment), logger))
    return {"payment": payment, "receipt_emailed_to": receipt_to,
            "subscription": await db.subscriptions.find_one({"id": sub_id}, {"_id": 0})}

# ===================================================================
# SUBSCRIPTION BILLING (Razorpay Subscriptions on Taskoora's own account)
# ===================================================================
billing_router = APIRouter(prefix="/billing", tags=["billing"])
# push_billing_state_to_pos is defined further down; it is looked up when a webhook is applied.
saas_billing_service = saas_billing.SaasBilling(
    db, lambda *args: push_billing_state_to_pos(*args), record_subscription_event, create_audit_log, logger, run=run_in_threadpool)


def billing_http_error(exc: "saas_billing.BillingError") -> HTTPException:
    return HTTPException(status_code=exc.status, detail={"code": exc.code, "message": exc.message})


async def stop_automatic_payment(sub: dict, at_period_end: bool = False):
    """Must succeed before a subscription is recorded as ended; otherwise Razorpay keeps charging the customer."""
    try:
        await saas_billing_service.stop_charging(sub, at_period_end=at_period_end)
    except saas_billing.BillingError as exc:
        raise HTTPException(status_code=exc.status, detail={"code": exc.code,
                            "message": f"The automatic payment could not be stopped, so nothing was changed. {exc.message}"}) from exc


async def bridge_json_body(request: Request) -> dict:
    try:
        data = await request.json()
    except ValueError:
        raise HTTPException(status_code=400, detail="Request body must be JSON")
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="Request body must be a JSON object")
    return data


async def admin_business_for_pos(pos_business_id: str, tenant_id) -> dict:
    # tenant_id can arrive from a JSON body; only a plain string may reach the query, never an operator object.
    if tenant_id is not None and not isinstance(tenant_id, str):
        raise HTTPException(status_code=400, detail="tenant_id must be a string")
    query = {"pos_external_id": pos_business_id}
    if tenant_id:
        query["pos_tenant_id"] = tenant_id
    business = await db.businesses.find_one(query, {"_id": 0, "id": 1, "name": 1, "email": 1, "phone": 1})
    if not business:
        raise HTTPException(status_code=404, detail={"code": "BUSINESS_NOT_MANAGED", "message": "This business is not managed by Taskoora AdminCore"})
    return business


@billing_router.post("/razorpay/webhook")
async def razorpay_subscription_webhook(request: Request):
    raw = await request.body()
    try:
        body = json.loads(raw or b"{}")
    except ValueError:
        return Response(status_code=400)
    status = await saas_billing_service.handle_webhook(raw, request.headers.get("x-razorpay-signature", ""), request.headers.get("x-razorpay-event-id", ""), body)
    return Response(status_code=status)


@billing_router.get("/pos/{pos_business_id}")
async def pos_billing_status(pos_business_id: str, request: Request, tenant_id: Optional[str] = Query(None)):
    require_pos_bridge_sync_key(request)
    business = await admin_business_for_pos(pos_business_id, tenant_id)
    return await saas_billing_service.status_for(business["id"])


@billing_router.post("/pos/{pos_business_id}/checkout")
async def pos_billing_checkout(pos_business_id: str, request: Request):
    require_pos_bridge_sync_key(request)
    data = await bridge_json_body(request)
    business = await admin_business_for_pos(pos_business_id, data.get("tenant_id"))
    actor = {"id": f"pos-owner:{str(data.get('actor_id') or '')[:60]}", "email": str(data.get("actor_email") or "")[:120]}
    try:
        return await saas_billing_service.start_checkout(business["id"], data.get("plan_slug"), data.get("billing_cycle") or "monthly", actor,
                                                         notify_email=data.get("notify_email"), notify_phone=data.get("notify_phone"))
    except saas_billing.BillingError as exc:
        raise billing_http_error(exc) from exc


@billing_router.post("/pos/{pos_business_id}/cancel")
async def pos_billing_cancel(pos_business_id: str, request: Request):
    require_pos_bridge_sync_key(request)
    data = await bridge_json_body(request)
    business = await admin_business_for_pos(pos_business_id, data.get("tenant_id"))
    actor = {"id": f"pos-owner:{str(data.get('actor_id') or '')[:60]}", "email": str(data.get("actor_email") or "")[:120]}
    try:
        return await saas_billing_service.cancel(business["id"], actor)
    except saas_billing.BillingError as exc:
        raise billing_http_error(exc) from exc


@billing_router.get("/status/{business_id}")
async def admin_billing_status(business_id: str, request: Request):
    user = await get_current_user(request)
    require_platform_permission(user, "subscriptions.read")
    await validate_business_access(user, business_id)
    return await saas_billing_service.status_for(business_id)


class BillingCheckoutRequest(BaseModel):
    business_id: str
    plan_slug: str
    billing_cycle: str = "monthly"


@billing_router.post("/checkout")
async def admin_billing_checkout(data: BillingCheckoutRequest, request: Request):
    """A platform admin creates the payment page link for a customer (e.g. to send it by email)."""
    user = await get_current_user(request)
    require_platform_permission(user, "subscriptions.write")
    await validate_business_access(user, data.business_id)
    try:
        return await saas_billing_service.start_checkout(data.business_id, data.plan_slug, data.billing_cycle, user)
    except saas_billing.BillingError as exc:
        raise billing_http_error(exc) from exc


@billing_router.get("/check")
async def check_billing_connection(request: Request):
    """Taskoora staff: is Razorpay connected, and in test or live mode? Creates nothing and never returns a key."""
    user = await get_current_user(request)
    require_platform_permission(user, "subscriptions.read")
    return await saas_billing_service.check_connection()


@billing_router.get("/payments")
async def admin_billing_payments(request: Request, business_id: Optional[str] = Query(None)):
    user = await get_current_user(request)
    require_platform_permission(user, "subscriptions.read")
    if business_id:
        await validate_business_access(user, business_id)
    query = {"business_id": business_id} if business_id else {}
    return await db.billing_payments.find(query, {"_id": 0}).sort("created_at", -1).to_list(500)


@subscription_router.post("/lifecycle/run")
async def run_subscription_lifecycle(request: Request):
    """Run the automatic expiry now (respects SUBSCRIPTION_AUTO_EXPIRY)."""
    user = await get_current_user(request)
    require_platform_permission(user, "subscriptions.write")
    outcome = await run_subscription_expiry()
    await create_audit_log(None, user["id"], user["email"], "ran", "subscription_lifecycle", None, outcome)
    return outcome

@subscription_router.get("/addons/catalog")
async def list_addon_catalog(request: Request):
    await get_current_user(request)
    return await db.addon_catalog.find({}, {"_id": 0}).sort("code", 1).to_list(200)

@subscription_router.get("/business/{business_id}/addons")
async def list_business_addons(business_id: str, request: Request):
    user = await get_current_user(request)
    await validate_business_access(user, business_id)
    return await db.business_addons.find({"business_id": business_id}, {"_id": 0}).to_list(200)

@subscription_router.post("/addons")
async def grant_business_addon(data: BusinessAddonCreate, request: Request):
    user = await get_current_user(request)
    require_platform_permission(user, "entitlements.write")
    await validate_business_access(user, data.business_id)
    addon = await db.addon_catalog.find_one({"id": data.addon_id}, {"_id": 0})
    if not addon:
        raise HTTPException(status_code=404, detail="Add-on not found")
    doc = {"id": str(ObjectId()), "business_id": data.business_id, "addon_id": data.addon_id, "addon_code": addon["code"], "quantity": max(1, int(data.quantity or 1)), "status": data.status, "created_at": datetime.now(timezone.utc).isoformat(), "updated_at": datetime.now(timezone.utc).isoformat()}
    await db.business_addons.insert_one(doc)
    doc.pop("_id", None)
    await record_subscription_event(data.business_id, "ADDON_ADDED", user, {"addon_code": addon["code"], "quantity": doc["quantity"]})
    await create_audit_log(data.business_id, user["id"], user["email"], "created", "business_addon", doc["id"], {"addon": addon["code"]})
    return doc

@subscription_router.post("/entitlement-overrides")
async def upsert_entitlement_override(data: EntitlementOverrideCreate, request: Request):
    user = await get_current_user(request)
    require_platform_permission(user, "entitlements.write")
    await validate_business_access(user, data.business_id)
    reason = require_reason(data.reason)
    previous = await db.business_entitlement_overrides.find_one({"business_id": data.business_id, "feature_code": data.feature_code}, {"_id": 0, "enabled": 1, "reason": 1})
    await db.business_entitlement_overrides.update_one(
        {"business_id": data.business_id, "feature_code": data.feature_code},
        {"$set": {"enabled": data.enabled, "reason": data.reason, "updated_by": user["id"], "updated_at": datetime.now(timezone.utc).isoformat()}, "$setOnInsert": {"id": str(ObjectId()), "created_at": datetime.now(timezone.utc).isoformat()}},
        upsert=True,
    )
    await record_subscription_event(data.business_id, "ENTITLEMENT_OVERRIDDEN", user, {"feature_code": data.feature_code, "enabled": data.enabled})
    await create_audit_log(data.business_id, user["id"], user["email"], "overridden", "entitlement", data.feature_code, {"before": previous, "after": {"enabled": data.enabled}, "reason": reason})
    return {"message": "Entitlement override saved"}

@subscription_router.post("/limit-overrides")
async def upsert_limit_override(data: LimitOverrideCreate, request: Request):
    user = await get_current_user(request)
    require_platform_permission(user, "entitlements.write")
    await validate_business_access(user, data.business_id)
    reason = require_reason(data.reason)
    previous = await db.business_limit_overrides.find_one({"business_id": data.business_id, "limit_code": data.limit_code}, {"_id": 0, "value": 1, "reason": 1})
    await db.business_limit_overrides.update_one(
        {"business_id": data.business_id, "limit_code": data.limit_code},
        {"$set": {"value": data.value, "reason": data.reason, "updated_by": user["id"], "updated_at": datetime.now(timezone.utc).isoformat()}, "$setOnInsert": {"id": str(ObjectId()), "created_at": datetime.now(timezone.utc).isoformat()}},
        upsert=True,
    )
    await record_subscription_event(data.business_id, "LIMIT_OVERRIDDEN", user, {"limit_code": data.limit_code, "value": data.value})
    await create_audit_log(data.business_id, user["id"], user["email"], "overridden", "limit", data.limit_code, {"before": previous, "after": {"value": data.value}, "reason": reason})
    return {"message": "Limit override saved"}


class ReasonBody(BaseModel):
    reason: str = ""


class AddonStatusUpdate(BaseModel):
    status: str
    reason: str = ""


@subscription_router.get("/business/{business_id}/overrides")
async def list_business_overrides(business_id: str, request: Request):
    user = await get_current_user(request)
    await validate_business_access(user, business_id)
    return {
        "entitlement_overrides": await db.business_entitlement_overrides.find({"business_id": business_id}, {"_id": 0}).sort("feature_code", 1).to_list(200),
        "limit_overrides": await db.business_limit_overrides.find({"business_id": business_id}, {"_id": 0}).sort("limit_code", 1).to_list(100),
    }


@subscription_router.delete("/business/{business_id}/entitlement-overrides/{feature_code}")
async def delete_entitlement_override(business_id: str, feature_code: str, data: ReasonBody, request: Request):
    """Removing an override returns the feature to whatever the plan and add-ons grant."""
    user = await get_current_user(request)
    require_platform_permission(user, "entitlements.write")
    await validate_business_access(user, business_id)
    reason = require_reason(data.reason)
    previous = await db.business_entitlement_overrides.find_one_and_delete({"business_id": business_id, "feature_code": feature_code}, {"_id": 0})
    if not previous:
        raise HTTPException(status_code=404, detail="Override not found")
    await record_subscription_event(business_id, "ENTITLEMENT_OVERRIDE_REMOVED", user, {"feature_code": feature_code})
    await create_audit_log(business_id, user["id"], user["email"], "override_removed", "entitlement", feature_code, {"before": previous, "reason": reason})
    return {"message": "Entitlement override removed"}


@subscription_router.delete("/business/{business_id}/limit-overrides/{limit_code}")
async def delete_limit_override(business_id: str, limit_code: str, data: ReasonBody, request: Request):
    user = await get_current_user(request)
    require_platform_permission(user, "entitlements.write")
    await validate_business_access(user, business_id)
    reason = require_reason(data.reason)
    previous = await db.business_limit_overrides.find_one_and_delete({"business_id": business_id, "limit_code": limit_code}, {"_id": 0})
    if not previous:
        raise HTTPException(status_code=404, detail="Override not found")
    await record_subscription_event(business_id, "LIMIT_OVERRIDE_REMOVED", user, {"limit_code": limit_code})
    await create_audit_log(business_id, user["id"], user["email"], "override_removed", "limit", limit_code, {"before": previous, "reason": reason})
    return {"message": "Limit override removed"}


ADDON_STATUSES = ("active", "cancelled")


@subscription_router.put("/addons/{addon_grant_id}")
async def update_business_addon(addon_grant_id: str, data: AddonStatusUpdate, request: Request):
    """Cancel (or reactivate) a granted add-on. Grants are kept for history, never deleted."""
    user = await get_current_user(request)
    require_platform_permission(user, "entitlements.write")
    if data.status not in ADDON_STATUSES:
        raise HTTPException(status_code=400, detail=f"status must be one of: {', '.join(ADDON_STATUSES)}")
    grant = await db.business_addons.find_one({"id": addon_grant_id}, {"_id": 0})
    if not grant:
        raise HTTPException(status_code=404, detail="Add-on grant not found")
    await validate_business_access(user, grant["business_id"])
    reason = require_reason(data.reason)
    if grant.get("status") == data.status:
        return grant
    now_ts = datetime.now(timezone.utc).isoformat()
    await db.business_addons.update_one({"id": addon_grant_id}, {"$set": {"status": data.status, "updated_at": now_ts}})
    event = "ADDON_CANCELLED" if data.status == "cancelled" else "ADDON_REACTIVATED"
    await record_subscription_event(grant["business_id"], event, user, {"addon_code": grant.get("addon_code")})
    await create_audit_log(grant["business_id"], user["id"], user["email"], data.status, "business_addon", addon_grant_id,
                           {"addon": grant.get("addon_code"), "before": grant.get("status"), "reason": reason})
    return {**grant, "status": data.status, "updated_at": now_ts}


async def plan_pos_payload(plan: dict) -> dict:
    """What a plan alone gives in the POS (no add-ons or overrides): the same translation the POS receives."""
    rows = await db.plan_entitlements.find({"plan_id": plan["id"], "enabled": True}, {"_id": 0, "feature_code": 1}).to_list(500)
    features = {row["feature_code"]: True for row in rows} or {k: True for k, v in (plan.get("features") or {}).items() if v}
    limit_rows = await db.plan_limits.find({"plan_id": plan["id"]}, {"_id": 0}).to_list(200)
    limits = {row["limit_code"]: row.get("value") for row in limit_rows}
    return pos_entitlement_payload({"plan": plan, "features": features, "limits": limits, "module_overrides": {}})


@subscription_router.get("/business/{business_id}/plan-preview")
async def preview_plan_change(business_id: str, request: Request, plan_id: str = Query(...)):
    """Before changing a plan: which POS features the business gains or loses and how its limits change.
    Overrides and add-ons are kept by a plan change, so they are listed rather than recalculated."""
    user = await get_current_user(request)
    require_platform_permission(user, "subscriptions.read")
    business = await validate_business_access(user, business_id)
    target = await db.plans.find_one({"id": plan_id}, {"_id": 0})
    if not target:
        raise HTTPException(status_code=404, detail="Plan not found")
    sub = await db.subscriptions.find_one({"business_id": business_id}, {"_id": 0})
    current_plan = await db.plans.find_one({"id": sub["plan_id"]}, {"_id": 0}) if sub else None
    after = await plan_pos_payload(target)
    before = await plan_pos_payload(current_plan) if current_plan else {"plan": None, "enabled_features": [], "limits": {}}
    limit_keys = sorted(set(before["limits"]) | set(after["limits"]))
    linked = bool(business.get("pos_external_id") and business.get("pos_tenant_id"))
    return {
        "current_plan": {"id": current_plan["id"], "name": current_plan.get("name"), "slug": current_plan.get("slug")} if current_plan else None,
        "target_plan": {"id": target["id"], "name": target.get("name"), "slug": target.get("slug"), "pricing": target.get("pricing") or {},
                        "trial_days": target.get("trial_days") or 0},
        "subscription": {"id": sub["id"], "status": sub.get("status"), "billing_cycle": sub.get("billing_cycle"),
                         "auto_pay": saas_billing.pays_automatically(sub)} if sub else None,
        "pos_plan_before": before["plan"], "pos_plan_after": after["plan"],
        "gained": sorted(set(after["enabled_features"]) - set(before["enabled_features"])),
        "lost": sorted(set(before["enabled_features"]) - set(after["enabled_features"])),
        "kept": sorted(set(after["enabled_features"]) & set(before["enabled_features"])),
        "limits": [{"key": key, "before": before["limits"].get(key, "unset"), "after": after["limits"].get(key, "unset")} for key in limit_keys],
        "overrides_kept": await db.business_entitlement_overrides.count_documents({"business_id": business_id})
                          + await db.business_limit_overrides.count_documents({"business_id": business_id}),
        "addons_kept": await db.business_addons.count_documents({"business_id": business_id, "status": "active"}),
        "pos_linked": linked,
        "available_in_pos": bool(POS_PLAN_MAPPING.get(str(target.get("slug") or "").lower())),
    }


@subscription_router.get("/lifecycle/config")
async def subscription_lifecycle_config(request: Request):
    user = await get_current_user(request)
    require_platform_permission(user, "subscriptions.read")
    from subscription_lifecycle import expiry_mode, grace_days
    return {"mode": expiry_mode(), "grace_days": grace_days(), "setting": "SUBSCRIPTION_AUTO_EXPIRY",
            "grace_setting": "SUBSCRIPTION_GRACE_DAYS"}


async def read_live_pos_tenant(business: dict) -> dict:
    """The POS's own view of a tenant (plan, features, limits, usage). Never raises: failures are reported."""
    if not POS_CORE_API_BASE_URL:
        return {"available": False, "reason": "POS bridge is not configured"}
    if not business.get("pos_external_id") or not business.get("pos_tenant_id"):
        return {"available": False, "reason": "This restaurant is not linked to a POS yet"}
    try:
        headers = await pos_headers_for_admin_business(business["id"])
        result = await pos_core_session_request("GET", f"admincore/tenants/{business['pos_external_id']}",
                                                extra_headers=headers, use_login=False)
    except HTTPException as exc:
        return {"available": False, "reason": "The POS did not answer", "cause": compact_bridge_error_detail(exc.detail)}
    data = result.get("data", result) if isinstance(result, dict) else {}
    plan = data.get("plan") or {}
    return {
        "available": True,
        "plan": plan.get("key") if isinstance(plan, dict) else plan,
        "plan_name": plan.get("name") if isinstance(plan, dict) else None,
        "subscription": data.get("subscription") or {},
        "enabled_features": sorted(data.get("enabled_features") or []),
        "limits": plan.get("limits") if isinstance(plan, dict) else None,
        "limits_enforced": data.get("limits_enforced"),
        "usage": data.get("usage") or {},
    }


class PosFeatureChange(BaseModel):
    business: dict[str, bool] = {}
    outlets: dict[str, dict[str, bool]] = {}
    reason: str = ""
    expected_version: Optional[str] = None


async def pos_feature_control_target(business: dict) -> tuple[dict, str]:
    """Headers and POS path for a linked business whose POS supports feature control (capability feature_control)."""
    if not POS_CORE_API_BASE_URL or not business.get("pos_external_id") or not business.get("pos_tenant_id"):
        raise HTTPException(status_code=409, detail={"code": "POS_NOT_LINKED", "message": "This restaurant is not linked to a POS yet"})
    headers = await pos_headers_for_admin_business(business["id"])
    capabilities = await pos_core_session_request("GET", "admincore/capabilities", extra_headers=headers, use_login=False)
    capabilities = capabilities.get("data", capabilities) if isinstance(capabilities, dict) else {}
    if capabilities.get("feature_control") != 1:
        raise HTTPException(status_code=409, detail={"code": "POS_FEATURE_CONTROL_UNSUPPORTED",
                                                     "message": "The POS has not been updated to accept feature switches from AdminCore yet"})
    return headers, f"admincore/tenants/{business['pos_external_id']}/features"


POS_FEATURE_REFUSALS = {
    409: "These switches were changed in the POS after this page loaded. Reload and try again.",
    403: "The POS refused: this feature is not in the business's plan. Use \"Force on\" to grant it first.",
    404: "The POS does not know that outlet any more. Reload the page.",
    400: "The POS refused the change as invalid.",
}


def pos_feature_refusal(exc: HTTPException) -> HTTPException:
    """Keep the POS's own answer (stale version, not in plan, unknown outlet) instead of reporting a POS failure."""
    detail = exc.detail if isinstance(exc.detail, dict) else {}
    status = detail.get("status_code")
    if status not in POS_FEATURE_REFUSALS:
        return exc
    response = detail.get("response")
    code = response.get("code") or (response.get("error") or {}).get("code") if isinstance(response, dict) else None
    return HTTPException(status_code=status, detail={"code": code or "POS_REFUSED", "message": POS_FEATURE_REFUSALS[status]})


@business_router.get("/{business_id}/pos-features")
async def read_business_pos_features(business_id: str, request: Request):
    """The POS's business and per-outlet feature switches. Reports, never raises, when the POS cannot provide them."""
    user = await get_current_user(request)
    require_platform_permission(user, "subscriptions.read")
    business = await validate_business_access(user, business_id)
    try:
        headers, path = await pos_feature_control_target(business)
        result = await pos_core_session_request("GET", path, params={"tenant_id": business["pos_tenant_id"]},
                                                extra_headers=headers, use_login=False)
    except HTTPException as exc:
        detail = compact_bridge_error_detail(exc.detail)
        return {"available": False, "code": detail.get("code"), "reason": detail.get("message") or "The POS did not answer"}
    return {"available": True, **(result.get("data", result) if isinstance(result, dict) else {})}


@business_router.put("/{business_id}/pos-features")
async def change_business_pos_features(business_id: str, body: PosFeatureChange, request: Request):
    """Switch POS features on or off for the whole business or single outlets. Only within the plan: features
    outside the plan are granted with an entitlement override, so AdminCore stays the one source of truth."""
    user = await get_current_user(request)
    require_platform_permission(user, "entitlements.write")
    reason = require_reason(body.reason)
    if len(reason) > 500:
        raise HTTPException(status_code=400, detail="Keep the reason under 500 characters")
    if not body.business and not any(body.outlets.values()):
        raise HTTPException(status_code=400, detail="Choose at least one feature to change")
    business = await validate_business_access(user, business_id)
    headers, path = await pos_feature_control_target(business)
    payload = {
        "tenant_id": business["pos_tenant_id"], "request_id": f"fc_{uuid.uuid4().hex}",
        "business": body.business, "outlets": {k: v for k, v in body.outlets.items() if v},
        "allow_outside_plan": False, "reason": reason,
        "actor": {"id": user["id"], "email": user.get("email"), "name": user.get("name") or user.get("email")},
    }
    if body.expected_version:
        payload["expected_version"] = body.expected_version
    try:
        result = await pos_core_session_request("PUT", path, json=payload, extra_headers=headers, use_login=False)
    except HTTPException as exc:
        raise pos_feature_refusal(exc) from exc
    data = result.get("data", result) if isinstance(result, dict) else {}
    await create_audit_log(business_id, user["id"], user["email"], "pos_features_changed", "business", business_id,
                           {"reason": reason, "request_id": payload["request_id"], "changed": data.get("changed", [])})
    return {"available": True, **data}


@business_router.get("/{business_id}/pos-control")
async def business_pos_control(business_id: str, request: Request):
    """What AdminCore grants a business, what was last delivered to the POS, and what the POS reports live."""
    user = await get_current_user(request)
    require_platform_permission(user, "subscriptions.read")
    business = await validate_business_access(user, business_id)
    entitlements = await get_business_entitlements(business_id)
    desired = pos_entitlement_payload(entitlements) if entitlements.get("subscription_active") else None
    job = await db.pos_change_jobs.find_one({"_id": f"pos-snapshot:{business_id}:tenant-entitlements"},
                                             {"_id": 0, "status": 1, "attempts": 1, "updated_at": 1, "finished_at": 1, "run_after": 1, "last_error": 1})
    applied = business.get("pos_entitlements_applied")
    live = await read_live_pos_tenant(business)
    in_sync = None
    if desired is not None and live.get("available"):
        in_sync = (desired.get("plan") == live.get("plan")
                   and sorted(desired.get("enabled_features") or []) == live.get("enabled_features"))
    addons = await db.business_addons.find({"business_id": business_id}, {"_id": 0}).sort("created_at", -1).to_list(200)
    return {
        "business": {k: business.get(k) for k in ("id", "name", "status", "plan", "pos_external_id", "pos_tenant_id")},
        "subscription": entitlements.get("subscription"),
        "plan": {k: (entitlements.get("plan") or {}).get(k) for k in ("id", "name", "slug", "pricing")},
        "subscription_active": entitlements.get("subscription_active"),
        "desired": desired,
        "applied": applied,
        "delivery": job,
        "live": live,
        "in_sync": in_sync,
        "feature_catalog": [{"key": key, "admin_codes": list(codes)} for key, codes in POS_FEATURE_CODES.items()],
        "limit_catalog": [{"key": key, "admin_code": code} for key, code in POS_LIMIT_CODES.items()],
        "plan_mapping": POS_PLAN_MAPPING,
        "admin_features": entitlements.get("features"),
        "admin_limits": entitlements.get("limits"),
        "sources": entitlements.get("sources"),
        "addons": addons,
    }


# ===================================================================
# POS ADMIN OPERATIONS ROUTES
# ===================================================================
pos_admin_router = APIRouter(prefix="/pos-admin", tags=["pos-admin"])

def pos_resource_config(resource: str) -> dict:
    config = POS_ADMIN_RESOURCES.get(resource)
    if not config:
        raise HTTPException(status_code=404, detail="This POS area does not exist")
    return config

def require_pos_resource_writable(config: dict):
    require_local_write(config)

async def validate_pos_admin_business(user: dict, business_id: Optional[str]):
    await validate_business_access(user, business_id)

async def validate_pos_admin_write(user: dict, business_id: Optional[str]):
    """Changing a record needs owner or manager authority in that business, not merely somewhere: a person who
    manages one restaurant can be plain staff at another."""
    await validate_business_access(user, business_id)
    if not is_platform_staff(user):
        if not business_id:
            raise HTTPException(status_code=403, detail="Insufficient permissions")
        await require_business_management(user, business_id)

async def require_pos_bridge_access(user: dict, business_id: Optional[str]):
    if is_platform_staff(user):
        require_platform_permission(user, 'pos.read')
        return
    await require_module_for_business_scope(user, business_id, CORE_FEATURE_MODULES["pos_bridge"])

async def decorate_pos_records(records: list[dict]) -> list[dict]:
    business_ids = list({row.get("business_id") for row in records if row.get("business_id")})
    businesses = {}
    if business_ids:
        rows = await db.businesses.find({"id": {"$in": business_ids}}, {"_id": 0, "id": 1, "name": 1}).to_list(200)
        businesses = {row["id"]: row["name"] for row in rows}
    for row in records:
        row["business_name"] = businesses.get(row.get("business_id"), "All businesses" if not row.get("business_id") else "Unknown")
    return records

@pos_admin_router.get("/resources")
async def list_pos_admin_resources(request: Request, business_id: Optional[str] = Query(None)):
    user = await get_current_user(request)
    await validate_pos_admin_business(user, business_id)
    rows = []
    for key, value in POS_ADMIN_RESOURCES.items():
        try:
            await pos_read_filter(user, business_id, key)
        except HTTPException as exc:
            if exc.status_code == 403:
                continue
            raise
        module_slug = POS_RESOURCE_MODULES.get(key)
        enabled = True
        if business_id and module_slug:
            module_row = await ensure_business_module_row(business_id, module_slug)
            enabled = bool(module_row.get("enabled", False))
        if enabled or not business_id or (value.get("read_only") and is_platform_staff(user)):
            rows.append({"key": key, "module_slug": module_slug, **value})
    return rows

@pos_admin_router.get("/{resource}")
async def list_pos_admin_records(
    resource: str,
    request: Request,
    business_id: Optional[str] = Query(None),
    outlet_id: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    search: Optional[str] = Query(None),
    date_from: Optional[str] = Query(None),
    date_to: Optional[str] = Query(None),
    limit: int = Query(500, ge=1, le=500),
    offset: int = Query(0, ge=0),
):
    config = pos_resource_config(resource)
    user = await get_current_user(request)
    # Platform oversight of POS-owned snapshots does not enable a tenant feature.
    # Tenant users still need their business's module entitlement.
    if not (config.get("read_only") and is_platform_staff(user)):
        await require_module_for_business_scope(user, business_id, POS_RESOURCE_MODULES.get(resource))
    query = await pos_read_filter(user, business_id, resource)
    if config.get("read_only"):
        query["source_present"] = {"$ne": False}
    bridge_resource = None
    if business_id and await is_pos_connected_business(business_id):
        bridge_resource = next(
            (
                key
                for key, value in POS_BRIDGE_RESOURCES.items()
                if value.get("pos_resource") == resource or key == resource
            ),
            None,
        )
        if bridge_resource:
            await cleanup_mismatched_pos_imports(bridge_resource, business_id)
    if outlet_id:
        query["outlet_id"] = outlet_id
    if status and status != "all":
        query["status"] = status
    if search:
        query["$or"] = [
            {"title": {"$regex": re.escape(search), "$options": "i"}},
            {"category": {"$regex": re.escape(search), "$options": "i"}},
            {"owner_name": {"$regex": re.escape(search), "$options": "i"}},
            {"contact": {"$regex": re.escape(search), "$options": "i"}},
        ]
    query = report_filter(query, date_from=date_from, date_to=date_to)

    collection = db[config["collection"]]
    has_filters = bool(outlet_id or search or date_from or date_to or (status and status != "all"))
    refresh_job = None
    if business_id and bridge_resource and (not has_filters or config.get("read_only")):
        job = await enqueue_pos_read_snapshot(bridge_resource, business_id)
        refresh_job = {"id": job["id"], "status": job["status"], "run_after": job.get("run_after"), "finished_at": job.get("finished_at")}
    # Direct callers also use this function outside FastAPI's query conversion.
    limit = limit if isinstance(limit, int) else 500
    offset = offset if isinstance(offset, int) else 0
    cursor = collection.find(query, {"_id": 0}).sort([("created_at", -1), ("id", 1)])
    if offset:
        cursor = cursor.skip(offset)
    records = await cursor.to_list(limit)
    summary = await summarize_pos_collection(collection, query, '$metadata.total_spent' if resource == 'customers' else None)
    total = summary["total"]
    return {
        "resource": resource,
        "label": config["label"],
        "statuses": config["statuses"],
        "records": await decorate_pos_records(records),
        "refresh_job": refresh_job,
        "pagination": {"limit": limit, "offset": offset, "total": total, "has_more": offset + len(records) < total},
        "summary": summary,
    }

@pos_admin_router.get("/payments/report")
async def get_pos_payment_report(request: Request, business_id: Optional[str] = Query(None), outlet_id: Optional[str] = Query(None), date_from: Optional[str] = Query(None), date_to: Optional[str] = Query(None)):
    user = await get_current_user(request)
    await require_module_for_business_scope(user, business_id, POS_RESOURCE_MODULES["payments"])
    if business_id and await is_pos_connected_business(business_id):
        await cleanup_mismatched_pos_imports("payments", business_id)
    query = await pos_read_filter(user, business_id, "payments")
    query = report_filter(query, outlet_id=outlet_id, date_from=date_from, date_to=date_to)
    summary, groups = await asyncio.gather(summarize_pos_collection(db.pos_payments, query), payment_groups(db.pos_payments, query))
    if summary["invalid_amounts"]:
        groups["by_method"] = [{**row, "amount": None} for row in groups["by_method"]]
    return {
        "total_payments": summary["total"], "total_amount": summary["amount_total"],
        "amount_by_currency": summary["amount_by_currency"], "invalid_amounts": summary["invalid_amounts"],
        "by_status": summary["status_counts"], **groups,
        "definition": "Recorded payment amounts across matching statuses; not reconciled cash or net revenue",
    }

@pos_admin_router.get("/inventory/{record_id}/movements")
async def get_inventory_movements(record_id: str, request: Request):
    user = await get_current_user(request)
    scope = await pos_read_filter(user, None, "inventory")
    item = await db.pos_inventory_admin.find_one({"$and": [scope, {"id": record_id}]}, {"_id": 0})
    if not item:
        raise HTTPException(status_code=404, detail="Inventory item not found")
    await validate_pos_admin_business(user, item.get("business_id"))
    await require_business_module_enabled(item.get("business_id"), POS_RESOURCE_MODULES["inventory"])
    return await db.pos_inventory_movements.find({"$and": [scope, {"inventory_id": record_id, "business_id": item["business_id"]}]}, {"_id": 0}).sort("created_at", -1).to_list(200)

@pos_admin_router.get("/customers/{record_id}/order-history")
async def get_customer_order_history(record_id: str, request: Request, limit: int = Query(50, ge=1, le=250), offset: int = Query(0, ge=0)):
    user = await get_current_user(request)
    scope = await pos_read_filter(user, None, "customers")
    customer = await db.pos_customers.find_one({"$and": [scope, {"id": record_id}]}, {"_id": 0})
    if not customer:
        raise HTTPException(status_code=404, detail="Customer not found")
    await validate_pos_admin_business(user, customer.get("business_id"))
    await require_business_module_enabled(customer.get("business_id"), POS_RESOURCE_MODULES["customers"])
    saved_history = customer.get("order_history") or []
    source_id = customer.get("pos_external_id") or customer.get("external_id")
    identities = [{"customer_id": customer["id"]}]
    if source_id:
        identities += [{"metadata.customer_id": source_id}, {"metadata.customerId": source_id}]
    order_scope = await pos_read_filter(user, customer["business_id"], "sales-orders")
    limit = limit if isinstance(limit, int) else 50
    offset = offset if isinstance(offset, int) else 0
    history_query = {"$and": [order_scope, {"$or": identities}]}
    matching_orders = await db.pos_sales_orders.find(history_query, {"_id": 0}).sort([("created_at", -1), ("id", 1)]).skip(offset).to_list(limit)
    total = await db.pos_sales_orders.count_documents(history_query)
    return {"saved_history": saved_history, "orders": matching_orders,
            "pagination": {"offset": offset, "limit": limit, "total": total, "has_more": offset + len(matching_orders) < total}}

@pos_admin_router.get("/kitchen-kot/performance")
async def get_kitchen_performance(request: Request, business_id: Optional[str] = Query(None), outlet_id: Optional[str] = Query(None), date_from: Optional[str] = Query(None), date_to: Optional[str] = Query(None)):
    user = await get_current_user(request)
    await require_module_for_business_scope(user, business_id, POS_RESOURCE_MODULES["kitchen-kot"])
    if business_id and await is_pos_connected_business(business_id):
        await cleanup_mismatched_pos_imports("kitchen-tickets", business_id)
    query = await pos_read_filter(user, business_id, "kitchen-kot")
    query = report_filter(query, outlet_id=outlet_id, date_from=date_from, date_to=date_to)
    return await kitchen_groups(db.pos_kitchen_kot, query)

@pos_admin_router.get("/reports-analytics/summary")
async def get_reports_summary(request: Request, business_id: Optional[str] = Query(None), outlet_id: Optional[str] = Query(None), date_from: Optional[str] = Query(None), date_to: Optional[str] = Query(None)):
    user = await get_current_user(request)
    await require_module_for_business_scope(user, business_id, POS_RESOURCE_MODULES["reports-analytics"])
    if business_id and await is_pos_connected_business(business_id):
        for bridge_resource in ["orders", "bills", "payments", "inventory", "staff-shifts", "tables", "kitchen-tickets", "products", "outlets"]:
            await cleanup_mismatched_pos_imports(bridge_resource, business_id)
    query = await pos_read_filter(user, business_id, "reports-analytics")
    current = report_filter(query, outlet_id=outlet_id)
    period = report_filter(query, outlet_id=outlet_id, date_from=date_from, date_to=date_to)
    sales_query = {**period, "status": {"$nin": ["void", "cancelled", "canceled"]}}
    sales, payments, inventory, staff, taxes, products, outlets = await asyncio.gather(
        summarize_pos_collection(db.pos_bills, sales_query, bill_revenue_expression()),
        summarize_pos_collection(db.pos_payments, period), summarize_pos_collection(db.pos_inventory_admin, current),
        summarize_pos_collection(db.pos_staff_shifts, current), summarize_pos_collection(db.pos_taxes_charges, period),
        summarize_pos_collection(db.products, current), summarize_pos_collection(db.outlets, current))
    def count_status(summary, value):
        return next((row["count"] for row in summary["status_counts"] if row["status"] == value), 0)
    return {
        "sales": {"count": sales["positive"], "total": sales["amount_total"], "amount_by_currency": sales["amount_by_currency"], "definition": "Invoice sales after refunds, tax included; void/cancelled invoices excluded; selected UTC dates"},
        "products": {"count": products["total"], "active": products["active"], "definition": "Current product catalog; not filtered by product creation date"},
        "inventory": {"count": inventory["total"], "low_stock": count_status(inventory, "low_stock"), "definition": "Current stock records; not a historical stock valuation"},
        "payments": {"count": payments["total"], "total": payments["amount_total"], "amount_by_currency": payments["amount_by_currency"], "definition": "Recorded payments in the selected UTC dates; not reconciled cash"},
        "staff": {"count": staff["total"], "definition": "Current staff accounts. Attendance has a separate view."},
        "outlets": {"count": outlets["total"], "active": count_status(outlets, "active"), "definition": "Current outlets"},
        "taxes": {"count": taxes["total"], "definition": "Recorded invoice tax entries in the selected UTC dates; not a statutory return"},
    }

def csv_escape(value) -> str:
    text = "" if value is None else str(value)
    return '"' + text.replace('"', '""') + '"'

@pos_admin_router.get("/reports-analytics/export")
async def export_reports(
    request: Request,
    business_id: Optional[str] = Query(None),
    report_type: str = Query("sales"),
    format: str = Query("csv"),
    outlet_id: Optional[str] = Query(None),
    date_from: Optional[str] = Query(None),
    date_to: Optional[str] = Query(None),
):
    user = await get_current_user(request)
    await require_module_for_business_scope(user, business_id, POS_RESOURCE_MODULES["reports-analytics"])
    query = await pos_read_filter(user, business_id, "reports-analytics")
    source_map = {
        "sales": db.pos_bills,
        "products": db.products,
        "inventory": db.pos_inventory_admin,
        "payments": db.pos_payments,
        "staff": db.pos_staff_shifts,
        "outlets": db.outlets,
        "taxes": db.pos_taxes_charges,
    }
    collection = source_map.get(report_type)
    if collection is None:
        raise HTTPException(status_code=400, detail="Unsupported report_type")
    if format not in {"csv", "pdf"}:
        raise HTTPException(status_code=400, detail="Unsupported export format")
    dated = report_type in {"sales", "payments", "taxes"}
    query = report_filter(query, outlet_id=outlet_id, date_from=date_from if dated else None, date_to=date_to if dated else None)
    if report_type == "sales":
        query["status"] = {"$nin": ["void", "cancelled", "canceled"]}
    if report_type in {"sales", "payments"}:
        totals = await summarize_pos_collection(collection, query, bill_revenue_expression() if report_type == "sales" else None)
        if totals["invalid_amounts"]:
            raise HTTPException(409, "A source record contains an invalid amount; the report was withheld")
    cursor = collection.find(query, {"_id": 0}).sort([("created_at", -1), ("id", -1)])
    scope_label = (f'UTC dates: {date_from or "beginning"} to {date_to or "present"}' if dated else 'Current records; creation-date filters do not apply')
    if isinstance(outlet_id, str) and outlet_id:
        scope_label += f' · Outlet {outlet_id}'
    if report_type == "sales":
        scope_label += ' · Invoice sales after refunds, tax included; void/cancelled excluded'
    async def make_report(rows):
        if report_type == "sales":
            rows = [{**row, "metadata": {**(row.get("metadata") or {}), "total": str(bill_revenue(row))}} for row in rows]
        business_ids = {row.get("business_id") for row in rows if row.get("business_id")}
        if business_id:
            business_ids.add(business_id)
        business_rows = await db.businesses.find({"id": {"$in": list(business_ids)}},
            {"_id": 0, "id": 1, "name": 1}).to_list(len(business_ids)) if business_ids else []
        business_names = {business["id"]: business["name"] for business in business_rows}
        report = build_report(report_type, rows,
            business_name=business_names.get(business_id, "Selected business") if business_id else "All permitted businesses",
            business_names=None if business_id else business_names)
        report["scope_label"] = scope_label
        return report
    if format == "csv":
        async def stream_csv():
            index, first = 1, True
            try:
                while True:
                    batch = await cursor.to_list(500)
                    if not batch:
                        if first:
                            yield render_report_csv(await make_report([]))
                        break
                    yield render_report_csv(await make_report(batch), start_index=index, include_header=first)
                    index, first = index + len(batch), False
            finally:
                await cursor.close()
        return StreamingResponse(stream_csv(), media_type="text/csv", headers={"Content-Disposition": f"attachment; filename={report_type}-report.csv"})
    rows = await cursor.to_list(10001)
    await cursor.close()
    if len(rows) > 10000:
        raise HTTPException(status_code=413, detail="PDF supports up to 10,000 records. Narrow the date/outlet scope or use CSV for the complete dataset.")
    report = await make_report(rows)
    if format == "pdf":
        content = await run_in_threadpool(render_report_pdf, report)
        return Response(content=content, media_type="application/pdf", headers={"Content-Disposition": f"attachment; filename={report_type}-report.pdf"})
    return Response(content=render_report_csv(report), media_type="text/csv", headers={"Content-Disposition": f"attachment; filename={report_type}-report.csv"})

@pos_admin_router.get("/{resource}/{record_id}")
async def get_pos_admin_record(resource: str, record_id: str, request: Request):
    config = pos_resource_config(resource)
    user = await get_current_user(request)
    query = await pos_read_filter(user, None, resource)
    record = await db[config["collection"]].find_one({"$and": [query, {"id": record_id}]}, {"_id": 0})
    if not record or record.get("source_present") is False:
        raise HTTPException(status_code=404, detail="POS admin record not found")
    await validate_pos_admin_business(user, record.get("business_id"))
    if not (config.get("read_only") and is_platform_staff(user)):
        await require_business_module_enabled(record.get("business_id"), POS_RESOURCE_MODULES.get(resource))
    decorated = await decorate_pos_records([record])
    return decorated[0]

async def create_inventory_movement(record: dict, user: dict, movement_type: Optional[str], movement_quantity: Optional[float], note: str = ""):
    if not movement_type or movement_quantity in [None, ""]:
        return
    now_ts = datetime.now(timezone.utc).isoformat()
    qty = float(movement_quantity or 0)
    await db.pos_inventory_movements.insert_one({
        "id": str(ObjectId()),
        "inventory_id": record["id"],
        "business_id": record.get("business_id"),
        "outlet_id": record.get("outlet_id"),
        "movement_type": movement_type,
        "quantity": qty,
        "notes": note,
        "created_by": user["id"],
        "created_at": now_ts,
    })

@pos_admin_router.post("/{resource}")
async def create_pos_admin_record(resource: str, data: POSAdminRecord, request: Request):
    config = pos_resource_config(resource)
    user = await get_current_user(request)
    require_pos_resource_writable(config)
    require_roles(user, "platform_admin", "business_owner", "manager")
    if POS_RESOURCE_MODULES.get(resource) and not data.business_id:
        raise HTTPException(status_code=400, detail="business_id is required")
    await validate_pos_admin_write(user, data.business_id)
    require_local_write(config, connected=await is_pos_connected_business(data.business_id))
    await require_business_module_enabled(data.business_id, POS_RESOURCE_MODULES.get(resource))
    now_ts = datetime.now(timezone.utc).isoformat()
    status = data.status if data.status in config["statuses"] else config["statuses"][0]
    doc = {
        **data.model_dump(),
        "id": str(ObjectId()),
        "resource": resource,
        "status": status,
        "created_by": user["id"],
        "created_at": now_ts,
        "updated_at": now_ts,
    }
    if resource == "inventory":
        movement_qty = float(data.movement_quantity or 0)
        if data.amount is None and movement_qty:
            doc["amount"] = movement_qty if data.movement_type != "stock_out" else 0
        if doc.get("reorder_level") is not None and float(doc.get("amount") or 0) <= float(doc.get("reorder_level") or 0):
            doc["status"] = "low_stock"
    await db[config["collection"]].insert_one(doc)
    if resource == "inventory":
        await create_inventory_movement(doc, user, data.movement_type, data.movement_quantity, data.notes)
    await create_audit_log(doc.get("business_id"), user["id"], user["email"], "created", f"pos_admin:{resource}", doc["id"], {"title": doc["title"]})
    return {k: v for k, v in doc.items() if k != "_id"}

@pos_admin_router.put("/{resource}/{record_id}")
async def update_pos_admin_record(resource: str, record_id: str, data: POSAdminRecordUpdate, request: Request):
    config = pos_resource_config(resource)
    user = await get_current_user(request)
    require_pos_resource_writable(config)
    require_roles(user, "platform_admin", "business_owner", "manager")
    collection = db[config["collection"]]
    existing = await collection.find_one({"id": record_id}, {"_id": 0})
    if not existing:
        raise HTTPException(status_code=404, detail="POS admin record not found")
    await validate_pos_admin_write(user, existing.get("business_id"))
    require_local_write(config, existing, connected=await is_pos_connected_business(existing.get("business_id")))
    await require_business_module_enabled(existing.get("business_id"), POS_RESOURCE_MODULES.get(resource))
    update_data = {k: v for k, v in data.model_dump().items() if v is not None}
    if "business_id" in update_data:
        await validate_pos_admin_write(user, update_data.get("business_id"))
        await require_business_module_enabled(update_data.get("business_id"), POS_RESOURCE_MODULES.get(resource))
    if "status" in update_data and update_data["status"] not in config["statuses"]:
        raise HTTPException(status_code=400, detail=f"Invalid status for {config['label']}")
    if resource == "inventory" and update_data.get("movement_quantity") is not None:
        current_stock = float(existing.get("amount") or 0)
        movement_qty = float(update_data.get("movement_quantity") or 0)
        movement_type = update_data.get("movement_type") or "adjustment"
        if movement_type == "stock_in":
            update_data["amount"] = current_stock + movement_qty
        elif movement_type in ["stock_out", "wastage"]:
            update_data["amount"] = max(0, current_stock - movement_qty)
        elif movement_type == "adjustment":
            update_data["amount"] = movement_qty
    if resource == "inventory":
        projected_stock = float(update_data.get("amount", existing.get("amount") or 0) or 0)
        reorder_level = update_data.get("reorder_level", existing.get("reorder_level"))
        if reorder_level is not None and projected_stock <= float(reorder_level or 0):
            update_data["status"] = "low_stock"
    update_data["updated_at"] = datetime.now(timezone.utc).isoformat()
    await collection.update_one({"id": record_id}, {"$set": update_data})
    updated = await collection.find_one({"id": record_id}, {"_id": 0})
    if resource == "inventory":
        await create_inventory_movement(updated, user, update_data.get("movement_type"), update_data.get("movement_quantity"), update_data.get("notes", ""))
    await create_audit_log(updated.get("business_id"), user["id"], user["email"], "updated", f"pos_admin:{resource}", record_id, update_data)
    return updated

@pos_admin_router.delete("/{resource}/{record_id}")
async def delete_pos_admin_record(resource: str, record_id: str, request: Request):
    config = pos_resource_config(resource)
    user = await get_current_user(request)
    require_pos_resource_writable(config)
    require_roles(user, "platform_admin", "business_owner", "manager")
    collection = db[config["collection"]]
    existing = await collection.find_one({"id": record_id}, {"_id": 0})
    if not existing:
        raise HTTPException(status_code=404, detail="POS admin record not found")
    await validate_pos_admin_write(user, existing.get("business_id"))
    require_local_write(config, existing, connected=await is_pos_connected_business(existing.get("business_id")))
    await require_business_module_enabled(existing.get("business_id"), POS_RESOURCE_MODULES.get(resource))
    await collection.delete_one({"id": record_id})
    await create_audit_log(existing.get("business_id"), user["id"], user["email"], "deleted", f"pos_admin:{resource}", record_id, {"before": {"title": existing.get("title"), "status": existing.get("status"), "amount": existing.get("amount")}})
    return {"message": "POS admin record deleted"}


# ===================================================================
# POS PROJECT BRIDGE ROUTES
# ===================================================================
pos_bridge_router = APIRouter(prefix="/pos-bridge", tags=["pos-bridge"])

POS_BRIDGE_RESOURCES = {
    "businesses": {"endpoint": "sync/export/businesses", "endpoint_candidates": ["sync/export/businesses", "businesses"], "mode": "core", "collection": "businesses", "label": "Businesses"},
    "outlets": {"endpoint": "sync/export/outlets", "endpoint_candidates": ["sync/export/outlets", "outlets"], "mode": "core", "collection": "outlets", "label": "Outlets"},
    "products": {"endpoint": "sync/export/products", "endpoint_candidates": ["sync/export/products", "products"], "mode": "core", "collection": "products", "label": "Products"},
    "orders": {"endpoint": "sync/export/orders", "endpoint_candidates": ["sync/export/orders", "orders"], "mode": "pos_admin", "collection": "pos_sales_orders", "pos_resource": "sales-orders", "label": "Orders"},
    "bills": {"endpoint": "sync/export/bills", "endpoint_candidates": ["sync/export/bills", "billing", "bills"], "mode": "pos_admin", "collection": "pos_bills", "pos_resource": "bills", "label": "Bills"},
    "payments": {"endpoint": "sync/export/payments", "endpoint_candidates": ["sync/export/payments", "billing", "bills", "payments", "billing/payments"], "mode": "pos_admin", "collection": "pos_payments", "pos_resource": "payments", "label": "Payments"},
    "tables": {"endpoint": "sync/export/tables", "endpoint_candidates": ["sync/export/tables", "table-management", "tables"], "mode": "pos_admin", "collection": "pos_tables", "pos_resource": "tables", "label": "Tables"},
    "reservations": {"endpoint": "sync/export/reservations", "endpoint_candidates": ["sync/export/reservations", "reservations", "table-reservations"], "mode": "pos_admin", "collection": "pos_reservations", "pos_resource": "reservations", "label": "Reservations"},
    "customers": {"endpoint": "sync/export/customers", "endpoint_candidates": ["sync/export/customers", "customers", "crm/customers", "orders", "billing", "bills"], "mode": "pos_admin", "collection": "pos_customers", "pos_resource": "customers", "label": "Customers"},
    "kitchen-tickets": {"endpoint": "sync/export/kot", "endpoint_candidates": ["sync/export/kot", "kot", "kitchen", "billing"], "mode": "pos_admin", "collection": "pos_kitchen_kot", "pos_resource": "kitchen-kot", "label": "Kitchen Tickets"},
    "inventory": {"endpoint": "sync/export/inventory", "endpoint_candidates": ["sync/export/inventory", "inventory"], "mode": "pos_admin", "collection": "pos_inventory_admin", "pos_resource": "inventory", "label": "Inventory"},
    "staff-shifts": {"endpoint": "sync/export/staff", "endpoint_candidates": ["sync/export/staff", "staff-shifts", "staff", "attendance", "users"], "mode": "pos_admin", "collection": "pos_staff_shifts", "pos_resource": "staff-shifts", "label": "Staff Shifts"},
    "reports": {"endpoint": "sync/export/reports", "endpoint_candidates": ["sync/export/reports", "dashboard/stats"], "mode": "pos_admin", "collection": "pos_reports_analytics", "pos_resource": "reports-analytics", "label": "Reports"},
    "qr-ordering": {"endpoint": "sync/export/qr", "endpoint_candidates": ["sync/export/qr"], "mode": "pos_admin", "collection": "pos_qr_ordering", "pos_resource": "qr-ordering", "label": "QR Ordering"},
    "central-kitchen": {"endpoint": "sync/export/central-kitchen", "endpoint_candidates": ["sync/export/central-kitchen"], "mode": "pos_admin", "collection": "pos_central_kitchen", "pos_resource": "central-kitchen", "label": "Central Kitchen"},
    "taxes-charges": {"endpoint": "sync/export/taxes", "endpoint_candidates": ["sync/export/taxes"], "mode": "pos_admin", "collection": "pos_taxes_charges", "pos_resource": "taxes-charges", "label": "Taxes & Charges"},
    "discounts-coupons": {"endpoint": "sync/export/discounts", "endpoint_candidates": ["sync/export/discounts"], "mode": "pos_admin", "collection": "pos_discounts_coupons", "pos_resource": "discounts-coupons", "label": "Discounts / Coupons"},
    "suppliers-purchasing": {"endpoint": "sync/export/suppliers", "endpoint_candidates": ["sync/export/suppliers"], "mode": "pos_admin", "collection": "pos_suppliers_purchasing", "pos_resource": "suppliers-purchasing", "label": "Suppliers / Purchasing"},
    "expenses": {"endpoint": "sync/export/expenses", "endpoint_candidates": ["sync/export/expenses"], "mode": "pos_admin", "collection": "pos_expenses", "pos_resource": "expenses", "label": "Expenses"},
    "hardware-printers": {"endpoint": "sync/export/hardware", "endpoint_candidates": ["sync/export/hardware"], "mode": "pos_admin", "collection": "pos_hardware_printers", "pos_resource": "hardware-printers", "label": "Hardware / Printers"},
    "role-permissions": {"endpoint": "sync/export/permissions", "endpoint_candidates": ["sync/export/permissions"], "mode": "pos_admin", "collection": "pos_role_permissions", "pos_resource": "role-permissions", "label": "Role Permissions"},
    "notifications": {"endpoint": "sync/export/notifications", "endpoint_candidates": ["sync/export/notifications"], "mode": "pos_admin", "collection": "pos_notifications", "pos_resource": "notifications", "label": "Notifications"},
    "import-export": {"endpoint": "sync/export/import-export", "endpoint_candidates": ["sync/export/import-export"], "mode": "pos_admin", "collection": "pos_import_export", "pos_resource": "import-export", "label": "Import / Export"},
    "integrations-webhooks": {"endpoint": "sync/export/webhooks", "endpoint_candidates": ["sync/export/webhooks"], "mode": "pos_admin", "collection": "pos_integrations_webhooks", "pos_resource": "integrations-webhooks", "label": "Integrations / Webhooks"},
    "audit-security": {"endpoint": "sync/export/audit-security", "endpoint_candidates": ["sync/export/audit-security"], "mode": "pos_admin", "collection": "pos_audit_security", "pos_resource": "audit-security", "label": "Audit & Security"},
}

register_operations(POS_ADMIN_RESOURCES, POS_BRIDGE_RESOURCES, POS_RESOURCE_MODULES)
POS_BRIDGE_RESOURCES['privacy-erasures'] = {
    'endpoint': 'sync/export/privacy-erasures', 'mode': 'privacy', 'collection': 'pos_privacy_erasures',
    'label': 'Privacy erasures', 'internal_only': True,
}

_privacy_problem_logged = False

def projection_privacy():
    global _privacy_problem_logged
    current, previous, problem = privacy_secrets(os.environ, POS_CORE_API_KEY)
    if problem and not _privacy_problem_logged:
        _privacy_problem_logged = True
        logger.error("Privacy digest secret not used: %s", problem)
    return ProjectionPrivacy(db, current, [config['collection'] for config in POS_ADMIN_RESOURCES.values()], previous)

def pos_bridge_resource(resource: str) -> dict:
    if resource == "staff":
        resource = "staff-shifts"
    config = POS_BRIDGE_RESOURCES.get(resource)
    if not config:
        raise HTTPException(status_code=404, detail="This POS area does not exist")
    return config

def ensure_pos_bridge_config():
    if not POS_CORE_API_BASE_URL:
        raise HTTPException(status_code=503, detail="The admin panel is not connected to a POS yet. Taskoora support sets the POS address on the server.")

def normalize_pos_bridge_rows(payload):
    data = payload.get("data") if isinstance(payload, dict) and "data" in payload else payload
    if isinstance(data, dict):
        for key in ["records", "items", "results", "rows", "businesses", "outlets", "products", "orders", "bills", "payments", "tables", "qr_codes", "central_kitchen", "taxes", "discounts", "suppliers", "expenses", "hardware", "permissions", "notifications", "webhooks", "audit_security", "settings", "tickets", "kots", "inventory", "customers", "reservations", "staff", "shifts"]:
            if isinstance(data.get(key), list):
                return data[key]
        return [data]
    return data if isinstance(data, list) else []

def copy_row_scope(target: dict, source: dict) -> dict:
    for key in ["business_id", "businessId", "tenant_id", "tenantId", "pos_business_id", "pos_tenant_id"]:
        if source.get(key) and not target.get(key):
            target[key] = source.get(key)
    return target

SCOPE_DERIVED_POS_RESOURCES = {"payments", "customers", "kitchen-tickets", "reports"}

async def rows_with_expected_scope(resource: str, rows: list, business_id: Optional[str]) -> list:
    if not business_id or resource == "businesses" or resource not in SCOPE_DERIVED_POS_RESOURCES:
        return rows
    scope = await expected_pos_scope_for_business(business_id)
    scoped_rows = []
    for row in rows:
        if not isinstance(row, dict):
            scoped_rows.append(row)
            continue
        next_row = dict(row)
        if not pos_row_business_id(next_row):
            next_row["business_id"] = scope["business_id"]
            next_row["businessId"] = scope["business_id"]
        if not pos_row_tenant_id(next_row):
            next_row["tenant_id"] = scope["tenant_id"]
            next_row["tenantId"] = scope["tenant_id"]
        scoped_rows.append(next_row)
    return scoped_rows

def derive_payment_rows(rows: list) -> list:
    payments = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        bill_id = row.get("id") or row.get("invoice_id") or row.get("invoiceId")
        nested = row.get("payments") or row.get("payment_history") or row.get("paymentHistory") or row.get("transactions") or []
        if isinstance(nested, list) and nested:
            for index, payment in enumerate(nested):
                if isinstance(payment, dict):
                    payments.append(copy_row_scope({
                        **payment,
                        "id": payment.get("id") or f"{bill_id}-payment-{index}",
                        "invoice_id": bill_id,
                        "invoiceNumber": row.get("invoiceNumber") or row.get("invoice_number"),
                    }, row))
            continue
        payment_status = str(row.get("payment_status") or row.get("paymentStatus") or row.get("status") or "").lower()
        amount = row.get("paid_amount") or row.get("paidAmount") or row.get("amount_paid") or row.get("total") or row.get("amount")
        if payment_status in ["paid", "partial", "refunded", "failed", "reconciled"] or amount:
            payments.append(copy_row_scope({
                "id": f"{bill_id or external_id_for(row)}-payment",
                "title": row.get("invoiceNumber") or row.get("invoice_number") or row.get("title") or "POS Payment",
                "status": payment_status or "paid",
                "amount": amount or 0,
                "method": row.get("payment_method") or row.get("paymentMethod") or row.get("method") or "POS",
                "invoice_id": bill_id,
                "invoiceNumber": row.get("invoiceNumber") or row.get("invoice_number"),
                "customerName": row.get("customerName") or row.get("customer_name"),
                "customer_phone": row.get("customer_phone") or row.get("customerPhone"),
            }, row))
    return payments

def derive_customer_rows(rows: list) -> list:
    customers = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        if row.get('privacy_erased') or (row.get('metadata') or {}).get('privacy_erased'):
            continue
        name = row.get("customerName") or row.get("customer_name") or row.get("guest_name") or row.get("owner_name") or row.get("name")
        phone = row.get("customerPhone") or row.get("customer_phone") or row.get("phone") or row.get("contact")
        email = row.get("customerEmail") or row.get("customer_email") or row.get("email")
        if not any([name, phone, email]):
            continue
        key = (email or phone or name or external_id_for(row)).strip().lower()
        if key not in customers:
            customers[key] = copy_row_scope({
                "id": f"customer-{key}",
                "name": name or email or phone or "POS Customer",
                "email": email or "",
                "phone": phone or "",
                "status": "active",
                "order_count": 0,
                "total_spent": 0,
            }, row)
        customers[key]["order_count"] = int(customers[key].get("order_count") or 0) + 1
        customers[key]["total_spent"] = float(customers[key].get("total_spent") or 0) + float(row.get("total") or row.get("amount") or 0)
    return list(customers.values())

def derive_kitchen_rows(rows: list) -> list:
    tickets = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        items = row.get("items") or row.get("order_items") or row.get("orderItems") or []
        kitchen_status = row.get("kitchen_status") or row.get("kitchenStatus") or row.get("status")
        if isinstance(items, list) and items:
            for index, item in enumerate(items):
                ticket = item if isinstance(item, dict) else {"name": str(item)}
                tickets.append(copy_row_scope({
                    **ticket,
                    "id": ticket.get("id") or f"{external_id_for(row)}-kot-{index}",
                    "title": ticket.get("name") or ticket.get("title") or row.get("title") or "KOT Item",
                    "status": ticket.get("status") or kitchen_status or "pending",
                    "invoice_id": row.get("id") or row.get("invoice_id") or row.get("invoiceId"),
                    "table_number": row.get("table_number") or row.get("tableNumber"),
                }, row))
        elif kitchen_status:
            tickets.append(copy_row_scope({
                "id": f"{external_id_for(row)}-kot",
                "title": row.get("title") or row.get("invoiceNumber") or "KOT Ticket",
                "status": kitchen_status,
                "invoice_id": row.get("id") or row.get("invoice_id") or row.get("invoiceId"),
                "table_number": row.get("table_number") or row.get("tableNumber"),
            }, row))
    return tickets

async def prepare_pos_bridge_rows(resource: str, payload, business_id: Optional[str]) -> list:
    rows = normalize_pos_bridge_rows(payload)
    await validate_pos_rows_for_business(resource, rows, business_id)
    native_resource = payload.get("resource") if isinstance(payload, dict) else None
    expected_native = "kot" if resource == "kitchen-tickets" else resource
    if native_resource == expected_native or (rows and all(isinstance(row, dict) and row.get("sync_resource") == expected_native for row in rows)):
        return rows
    if resource == "payments":
        rows = derive_payment_rows(rows)
    elif resource == "customers":
        rows = derive_customer_rows(rows)
    elif resource == "kitchen-tickets":
        rows = derive_kitchen_rows(rows)
    return rows

def pos_row_business_id(row: dict) -> str:
    business = row.get("business")
    if isinstance(business, dict):
        business = business.get("id") or business.get("business_id") or business.get("businessId")
    return str(row.get("business_id") or row.get("businessId") or row.get("pos_business_id") or business or "").strip()

def pos_row_tenant_id(row: dict) -> str:
    tenant = row.get("tenant")
    if isinstance(tenant, dict):
        tenant = tenant.get("id") or tenant.get("tenant_id") or tenant.get("tenantId")
    return str(row.get("tenant_id") or row.get("tenantId") or row.get("pos_tenant_id") or tenant or "").strip()

async def expected_pos_scope_for_business(business_id: str) -> dict:
    business = await db.businesses.find_one(
        {"id": business_id},
        {"_id": 0, "id": 1, "name": 1, "pos_external_id": 1, "pos_tenant_id": 1},
    )
    if not business:
        raise HTTPException(status_code=404, detail="Business not found")
    expected_business_id = str(business.get("pos_external_id") or business_id).strip()
    expected_tenant_id = str(business.get("pos_tenant_id") or f"admincore-{business_id}").strip()
    return {
        "local_business_id": business_id,
        "business_name": business.get("name", ""),
        "business_id": expected_business_id,
        "tenant_id": expected_tenant_id,
    }

def validate_pos_row_scope(resource: str, row: dict, scope: dict):
    actual_business_id = pos_row_business_id(row)
    actual_tenant_id = pos_row_tenant_id(row)
    if not actual_business_id or not actual_tenant_id:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "POS_TENANT_SCOPE_MISSING",
                "resource": resource,
                "expected_business_id": scope["business_id"],
                "expected_tenant_id": scope["tenant_id"],
                "message": "POS returned data without business_id or tenant_id, so AdminCore refused to import it.",
            },
        )
    if actual_business_id != scope["business_id"]:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "POS_TENANT_SCOPE_MISMATCH",
                "resource": resource,
                "expected_business_id": scope["business_id"],
                "actual_business_id": actual_business_id,
                "expected_tenant_id": scope["tenant_id"],
                "actual_tenant_id": actual_tenant_id,
                "message": "POS returned data for a different business, so AdminCore refused to import it.",
            },
        )
    if actual_tenant_id and scope["tenant_id"] and actual_tenant_id != scope["tenant_id"]:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "POS_TENANT_SCOPE_MISMATCH",
                "resource": resource,
                "expected_business_id": scope["business_id"],
                "actual_business_id": actual_business_id,
                "expected_tenant_id": scope["tenant_id"],
                "actual_tenant_id": actual_tenant_id,
                "message": "POS returned data for a different tenant, so AdminCore refused to import it.",
            },
        )

async def validate_pos_rows_for_business(resource: str, rows: list, business_id: Optional[str]) -> list:
    if not business_id:
        return rows
    scope = await expected_pos_scope_for_business(business_id)
    for row in rows:
        if not isinstance(row, dict):
            raise HTTPException(status_code=502, detail="POS returned a malformed record")
        validate_pos_row_scope(resource, row, scope)
    return rows

async def assert_pos_row_scope(resource: str, row: dict, business_id: Optional[str]):
    if not business_id or resource == "businesses":
        return
    scope = await expected_pos_scope_for_business(business_id)
    validate_pos_row_scope(resource, row, scope)

async def cleanup_mismatched_pos_imports(resource: str, business_id: Optional[str]):
    if not business_id or resource == "businesses":
        return
    config = pos_bridge_resource(resource)
    collection = db[config["collection"]]
    scope = await expected_pos_scope_for_business(business_id)
    quarantine_filter = {
        "business_id": business_id,
        "$or": [
            {"source": {"$in": ["pos", "pos-bridge"]}, "pos_business_id": {"$exists": False}},
            {"source": {"$in": ["pos", "pos-bridge"]}, "pos_business_id": ""},
            {"source": {"$in": ["pos", "pos-bridge"]}, "pos_business_id": {"$ne": scope["business_id"]}},
            {"pos_synced": True, "pos_business_id": {"$exists": False}},
            {"pos_synced": True, "pos_business_id": ""},
            {"pos_synced": True, "pos_business_id": {"$ne": scope["business_id"]}},
        ],
    }
    await collection.update_many(
        quarantine_filter,
        {
            "$set": {
                "tenant_scope_status": "quarantined",
                "tenant_scope_error": {
                    "code": "POS_TENANT_SCOPE_UNVERIFIED",
                    "expected_business_id": scope["business_id"],
                    "expected_tenant_id": scope["tenant_id"],
                },
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }
        },
    )
    if resource in ["staff", "staff-shifts"]:
        await db.users.update_many(
            {
                "business_ids": business_id,
                "pos_synced": True,
                "$or": [
                    {"pos_business_id": {"$exists": False}},
                    {"pos_business_id": ""},
                    {"pos_business_id": {"$ne": scope["business_id"]}},
                ],
            },
            {
                "$pull": {"business_ids": business_id},
                "$set": {
                    "tenant_scope_status": "quarantined",
                    "tenant_scope_error": {
                        "code": "POS_TENANT_SCOPE_UNVERIFIED",
                        "expected_business_id": scope["business_id"],
                        "expected_tenant_id": scope["tenant_id"],
                    },
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                },
            },
        )

async def pos_bridge_request(resource: str, params: dict | None = None, business_id: Optional[str] = None):
    if not business_id:
        raise HTTPException(status_code=400, detail={"code": "POS_TENANT_SCOPE_MISSING", "message": "Select a business before syncing or viewing POS data."})
    ensure_pos_bridge_config()
    raise_if_pos_rate_limited(resource)
    config = pos_bridge_resource(resource)
    endpoint_candidates = config.get("endpoint_candidates") or [config["endpoint"]]
    headers = {}
    if POS_CORE_API_KEY:
        headers["Authorization"] = f"Bearer {POS_CORE_API_KEY}"
        headers["x-api-key"] = POS_CORE_API_KEY
    if business_id:
        headers.update(await pos_headers_for_admin_business(business_id))
    request_params = dict(params or {})
    request_params.setdefault("limit", 250)
    if not request_params.get('cursor') and not request_params.get('offset'):
        request_params.setdefault('consistent', 'true')
        request_params.setdefault('snapshot_request', str(uuid.uuid4()))
    if business_id and resource != "businesses":
        request_params.setdefault("business_id", headers.get("business_id") or headers.get("x-business-id"))
        request_params.setdefault("businessId", headers.get("business_id") or headers.get("x-business-id"))
        request_params.setdefault("tenant_id", headers.get("tenant_id") or headers.get("x-tenant-id"))
        request_params.setdefault("tenantId", headers.get("tenantId") or headers.get("x-tenant-id"))

    def do_request():
        session = requests.Session()
        last_response = None
        for index, endpoint in enumerate(endpoint_candidates):
            url = f"{POS_CORE_API_BASE_URL}/api/{endpoint.strip('/')}"
            response = send_pos_request(session, "GET", url, params=request_params, headers=headers, timeout=POS_CORE_REQUEST_TIMEOUT_SECONDS)
            response = await_export(response, lambda page_params: send_pos_request(session, 'GET', url,
                params=page_params, headers=headers, timeout=POS_CORE_REQUEST_TIMEOUT_SECONDS), request_params)
            last_response = response
            if response.status_code == 429:
                cooldown = mark_pos_rate_limited(response)
                raise HTTPException(status_code=429, detail={
                    "code": "POS_RATE_LIMITED",
                    "resource": resource,
                    "endpoint": endpoint,
                    "retry_after_seconds": cooldown,
                    "message": f"POS returned 429 Too Many Requests. AdminCore paused POS sync for {cooldown} seconds.",
                })
            if response.status_code == 404 and index < len(endpoint_candidates) - 1:
                continue
            if resource == "businesses" and response.status_code == 404:
                products_response = send_pos_request(session, "GET",
                    f"{POS_CORE_API_BASE_URL}/api/products",
                    params=request_params,
                    headers=headers,
                    timeout=POS_CORE_REQUEST_TIMEOUT_SECONDS,
                )
                products_response.raise_for_status()
                product_rows = normalize_pos_bridge_rows(products_response.json())
                businesses = {}
                for row in product_rows:
                    business_external_id = row.get("business_id") or row.get("businessId")
                    if business_external_id and business_external_id not in businesses:
                        businesses[business_external_id] = {
                            "id": business_external_id,
                            "business_id": business_external_id,
                            "tenantId": row.get("tenantId") or row.get("tenant_id"),
                            "tenant_id": row.get("tenantId") or row.get("tenant_id"),
                            "name": row.get("business_name") or row.get("businessName") or f"POS Business {str(business_external_id)[:8]}",
                            "type": "restaurant",
                            "plan": "starter",
                            "status": "active",
                        }
                return list(businesses.values())
            response.raise_for_status()
            payload = response.json()
            pagination = payload.get("meta", {}).get("pagination", {}) if isinstance(payload, dict) else {}
            if not pagination:
                return payload
            rows = normalize_pos_bridge_rows(payload)
            seen = set()
            def verify_page(page_rows):
                for row in page_rows:
                    identity = external_id_for(row)
                    if identity in seen:
                        raise HTTPException(502, {"code": "POS_PAGINATION_CHANGED", "message": "POS returned a repeated record during export. The snapshot was withheld; retry after source changes settle."})
                    seen.add(identity)
            verify_page(rows)
            previous_offset = int(pagination.get("offset", 0))
            started_at_zero = previous_offset == 0 and not request_params.get("cursor")
            strategy = pagination.get("strategy")
            complete_scope = pagination.get("complete_scope") is True
            pages = 1
            while pagination.get("has_more"):
                next_offset = pagination.get("next_offset")
                if not isinstance(next_offset, int) or next_offset <= previous_offset or pages >= 5000:
                    raise HTTPException(status_code=502, detail={"code": "POS_PAGINATION_INVALID", "message": "POS export pagination did not complete; no partial snapshot was imported."})
                next_params = {**request_params, "offset": next_offset, "limit": pagination["limit"]}
                if strategy in {"bounded-id-v1", "frozen-snapshot-v1"}:
                    cursor = pagination.get("next_cursor")
                    if not isinstance(cursor, str) or not cursor or len(cursor) > 8192:
                        raise HTTPException(502, "POS export omitted its stable continuation")
                    next_params["cursor"] = cursor
                next_response = send_pos_request(session, "GET", url, params=next_params, headers=headers, timeout=POS_CORE_REQUEST_TIMEOUT_SECONDS)
                next_response.raise_for_status()
                next_payload = next_response.json()
                if (next_payload.get("business_id") != payload.get("business_id") or next_payload.get("tenant_id") != payload.get("tenant_id")
                        or next_payload.get("resource") != payload.get("resource")):
                    raise HTTPException(status_code=409, detail={"code": "POS_TENANT_SCOPE_MISMATCH", "message": "POS changed business scope during pagination"})
                page_rows = normalize_pos_bridge_rows(next_payload)
                verify_page(page_rows)
                rows.extend(page_rows)
                pagination = next_payload.get("meta", {}).get("pagination")
                if not isinstance(pagination, dict):
                    raise HTTPException(status_code=502, detail="POS export omitted pagination metadata")
                if pagination.get("strategy") != strategy:
                    raise HTTPException(502, "POS changed export strategy during pagination")
                if strategy == 'frozen-snapshot-v1' and next_payload.get('meta', {}).get('snapshot') != payload.get('meta', {}).get('snapshot'):
                    raise HTTPException(502, 'POS changed its frozen export snapshot during pagination')
                complete_scope = complete_scope and pagination.get("complete_scope") is True
                if pagination.get("offset") != next_offset:
                    raise HTTPException(502, "POS export did not acknowledge the requested page offset")
                previous_offset = next_offset
                pages += 1
            return {**payload, "items": rows, "data": rows, "count": len(rows), "meta": {**payload.get("meta", {}), "pagination": {**pagination, "has_more": False, "complete_scope": complete_scope and started_at_zero}, "complete_snapshot": started_at_zero}}
        if last_response:
            last_response.raise_for_status()
        return []

    try:
        payload = await run_in_threadpool(do_request)
        await validate_pos_rows_for_business(resource, await prepare_pos_bridge_rows(resource, payload, business_id), business_id)
        return payload
    except HTTPException:
        raise
    except requests.RequestException as exc:
        detail = requests_error_detail(exc, f"POS bridge request for {resource}")
        detail.update({
            "code": "POS_BRIDGE_REQUEST_FAILED",
            "resource": resource,
            "endpoint": config.get("endpoint"),
            "tried": endpoint_candidates,
        })
        if detail.get("status_code") == 429:
            cooldown = mark_pos_rate_limited(getattr(exc, "response", None))
            raise HTTPException(status_code=429, detail={**detail, "code": "POS_RATE_LIMITED", "retry_after_seconds": cooldown}) from exc
        raise HTTPException(status_code=502, detail=detail) from exc

async def pos_core_session_request(method: str, endpoint: str, json: dict | None = None, params: dict | None = None, extra_headers: Optional[dict] = None, login_email: Optional[str] = None, login_password: Optional[str] = None, use_login: bool = True):
    ensure_pos_bridge_config()
    raise_if_pos_rate_limited(endpoint)
    headers = {}
    if POS_CORE_API_KEY:
        headers["Authorization"] = f"Bearer {POS_CORE_API_KEY}"
        headers["x-api-key"] = POS_CORE_API_KEY
    if extra_headers:
        headers.update(extra_headers)

    def do_request():
        session = requests.Session()
        if use_login:
            pos_core_login(session, headers, login_email, login_password)
        response = send_pos_request(session,
            method,
            f"{POS_CORE_API_BASE_URL}/api/{endpoint.strip('/')}",
            json=json,
            params=params or {},
            headers=headers,
            timeout=POS_CORE_REQUEST_TIMEOUT_SECONDS,
        )
        if response.status_code == 429:
            cooldown = mark_pos_rate_limited(response)
            raise HTTPException(status_code=429, detail={
                "code": "POS_RATE_LIMITED",
                "resource": endpoint,
                "retry_after_seconds": cooldown,
                "message": f"POS returned 429 Too Many Requests. AdminCore paused POS calls for {cooldown} seconds.",
            })
        response.raise_for_status()
        return response.json()

    try:
        return await run_in_threadpool(do_request)
    except HTTPException:
        raise
    except requests.RequestException as exc:
        detail = requests_error_detail(exc, f"POS core request for {endpoint}")
        if detail.get("status_code") == 429:
            cooldown = mark_pos_rate_limited(getattr(exc, "response", None))
            raise HTTPException(status_code=429, detail={**detail, "code": "POS_RATE_LIMITED", "retry_after_seconds": cooldown}) from exc
        raise HTTPException(status_code=502, detail=detail) from exc

async def pos_headers_for_admin_business(business_id: Optional[str]) -> dict:
    if not business_id:
        return {}
    business = await db.businesses.find_one(
        {"id": business_id},
        {"_id": 0, "id": 1, "pos_external_id": 1, "pos_tenant_id": 1},
    )
    if not business:
        raise HTTPException(status_code=404, detail="Business not found")
    if not business.get("pos_external_id") or not business.get("pos_tenant_id"):
        raise HTTPException(status_code=409, detail={"code": "POS_TENANT_SCOPE_MISSING", "message": "Complete POS business provisioning before syncing records."})
    pos_business_id = str(business["pos_external_id"])
    tenant_id = str(business["pos_tenant_id"])
    return {
        "business_id": pos_business_id,
        "x-business-id": pos_business_id,
        "tenant_id": tenant_id,
        "tenantId": tenant_id,
        "x-tenant-id": tenant_id,
    }

SUBSCRIPTION_STATUSES = ["active", "trial", "trialing", "renewal", "past_due", "suspended", "expired", "cancelled", access_policy.PENDING]
# Admin subscription status -> the state the POS enforces. Data is never deleted in any of them.
POS_SUBSCRIPTION_STATUS = {
    "active": "active", "renewal": "active", "trial": "trialing", "trialing": "trialing",
    "past_due": "past_due", "suspended": "suspended", "expired": "expired", "cancelled": "cancelled",
    # Waiting for the first payment: the POS stays closed (nobody can sign in) until it arrives.
    access_policy.PENDING: "suspended",
}

def effective_pos_status(business_status: Optional[str], subscription_status: Optional[str]) -> str:
    if business_status in ("suspended", "inactive"):
        return "suspended"
    return POS_SUBSCRIPTION_STATUS.get(subscription_status or "", "active")

async def push_pos_tenant_state(business_id: str, pos_status: str, period_end: Optional[str] = None):
    """Tell the customer application about a lifecycle change. No-op for businesses the POS has never seen."""
    if not POS_CORE_API_BASE_URL:
        return None
    business = await db.businesses.find_one({"id": business_id}, {"_id": 0, "pos_external_id": 1, "pos_tenant_id": 1})
    if not business or not business.get("pos_external_id") or not business.get("pos_tenant_id"):
        return None
    headers = await pos_headers_for_admin_business(business_id)
    payload = {"subscription_status": pos_status, "billing_status": pos_status}
    if period_end:
        payload["current_period_end"] = period_end
    try:
        return await pos_core_session_request("PUT", f"admincore/tenants/{business['pos_external_id']}/subscription", json=payload, extra_headers=headers, use_login=False)
    except HTTPException as exc:
        raise HTTPException(status_code=502, detail={"code": "POS_TENANT_STATE_NOT_APPLIED", "message": "The POS did not accept the change, so nothing was saved. Retry when the POS is reachable.", "cause": compact_bridge_error_detail(exc.detail)}) from exc

async def push_billing_state_to_pos(business_id: str, new_subscription_status: str, period_end: Optional[str], plan_slug: Optional[str]):
    """Like push_subscription_status_to_pos, and also moves the POS to the plan that was paid for."""
    if not POS_CORE_API_BASE_URL:
        return None
    business = await db.businesses.find_one({"id": business_id}, {"_id": 0, "status": 1, "pos_external_id": 1, "pos_tenant_id": 1}) or {}
    if not business.get("pos_external_id") or not business.get("pos_tenant_id"):
        return None
    headers = await pos_headers_for_admin_business(business_id)
    pos_status = effective_pos_status(business.get("status"), new_subscription_status)
    payload = {"subscription_status": pos_status, "billing_status": pos_status}
    if period_end:
        payload["current_period_end"] = period_end
    if plan_slug and saas_billing.PLAN_TO_POS.get(plan_slug):
        payload["plan"] = saas_billing.PLAN_TO_POS[plan_slug]
    try:
        result = await pos_core_session_request("PUT", f"admincore/tenants/{business['pos_external_id']}/subscription", json=payload, extra_headers=headers, use_login=False)
    except HTTPException as exc:
        raise HTTPException(status_code=502, detail={"code": "POS_TENANT_STATE_NOT_APPLIED", "message": "The POS did not accept the change.", "cause": compact_bridge_error_detail(exc.detail)}) from exc
    if payload.get("plan"):
        # Setting a plan makes the POS fall back to that plan's own limits. Forget what was applied before, so
        # reconcile_pos_entitlements sends this business's real features and limits again (within 30 seconds).
        await db.businesses.update_one({"id": business_id}, {"$unset": {"pos_entitlements_applied": ""}})
    return result

async def business_linked_to_pos(business_id: str) -> bool:
    business = await db.businesses.find_one({"id": business_id}, {"_id": 0, "pos_external_id": 1, "pos_tenant_id": 1}) or {}
    return bool(POS_CORE_API_BASE_URL and business.get("pos_external_id") and business.get("pos_tenant_id"))

async def push_access_state_after_provisioning(business_id: str):
    """A new POS account is created open. Its subscription may have been saved while the account was still being
    set up, when there was nothing to tell the POS, so send the real plan and state now. With pay-before-access
    on, a business with no subscription yet is closed until one is started and paid."""
    sub = await db.subscriptions.find_one({"business_id": business_id}, {"_id": 0})
    if sub:
        plan_slug = sub.get("plan_slug") if saas_billing.PLAN_TO_POS.get(sub.get("plan_slug") or "") else None
        await push_billing_state_to_pos(business_id, sub.get("status"), subscription_dates.pos_period_end(sub.get("status"), sub), plan_slug)
    elif access_policy.enabled():
        await push_pos_tenant_state(business_id, "suspended")

async def push_admin_plan_to_pos(business_id: str, subscription_status: str, period_end: Optional[str], plan_slug: str):
    """An administrator's plan choice: the POS must receive the plan itself, not only the subscription status."""
    business = await db.businesses.find_one({"id": business_id}, {"_id": 0, "pos_external_id": 1, "pos_tenant_id": 1}) or {}
    linked = bool(POS_CORE_API_BASE_URL and business.get("pos_external_id") and business.get("pos_tenant_id"))
    if linked and not saas_billing.PLAN_TO_POS.get(plan_slug):
        raise HTTPException(status_code=400, detail={"code": "PLAN_NOT_AVAILABLE_IN_POS",
                                                     "message": f"The plan '{plan_slug}' has no POS equivalent, so it cannot be given to a POS-linked business."})
    return await push_billing_state_to_pos(business_id, subscription_status, period_end, plan_slug)

async def push_business_lifecycle_to_pos(business: dict, new_business_status: str):
    sub = await db.subscriptions.find_one({"business_id": business["id"]}, {"_id": 0, "status": 1, "current_period_end": 1})
    await push_pos_tenant_state(business["id"], effective_pos_status(new_business_status, (sub or {}).get("status")), (sub or {}).get("current_period_end"))

async def push_subscription_status_to_pos(business_id: str, new_subscription_status: str, period_end: Optional[str]):
    business = await db.businesses.find_one({"id": business_id}, {"_id": 0, "status": 1}) or {}
    await push_pos_tenant_state(business_id, effective_pos_status(business.get("status"), new_subscription_status), period_end)

def admin_role_to_pos_role(role: str) -> str:
    if role == "business_owner":
        return "Owner"
    if role in ["manager", "support_admin", "platform_admin"]:
        return "Manager"
    return "Waiter"

async def is_pos_connected_business(business_id: str) -> bool:
    if not business_id or not POS_CORE_API_BASE_URL:
        return False
    business = await db.businesses.find_one({"id": business_id}, {"_id": 0, "pos_external_id": 1, "pos_synced": 1, "pos_bridge_default": 1})
    return bool(business and (business.get("pos_external_id") or business.get("pos_synced") or business.get("pos_bridge_default")))


async def enqueue_pos_read_snapshot(resource: str, business_id: str) -> dict:
    """Read cached records without creating impossible jobs for partial links.

    Ownership checks still treat a partial link as POS-owned. This guard only
    controls automatic read refreshes; it must never enable local writes.
    """
    business = await db.businesses.find_one({"id": business_id}, {"_id": 0, "pos_external_id": 1, "pos_tenant_id": 1})
    if not business:
        raise HTTPException(404, "Business not found")
    if not business.get("pos_external_id") or not business.get("pos_tenant_id"):
        return {"id": None, "status": "setup_required", "message": "Verify this business's POS connection in Businesses before refreshing records."}
    return await pos_sync_worker.enqueue_snapshot(resource, business_id, fresh_for_seconds=60)

async def ensure_default_outlet_for_business(
    business_id: str,
    user: Optional[dict] = None,
    sync_to_pos: bool = True,
    pos_business_id: Optional[str] = None,
    pos_tenant_id: Optional[str] = None,
) -> Optional[dict]:
    if not business_id:
        return None
    now_ts = datetime.now(timezone.utc).isoformat()
    business = await db.businesses.find_one({"id": business_id}, {"_id": 0})
    if not business:
        return None
    resolved_pos_business_id = pos_business_id or business.get("pos_external_id") or business_id
    resolved_pos_tenant_id = pos_tenant_id or business.get("pos_tenant_id") or f"admincore-{business_id}"
    existing = await db.outlets.find_one({"business_id": business_id, "deleted_at": None}, {"_id": 0}, sort=[("created_at", 1)])
    if existing:
        verified_link = (
            existing.get("pos_synced") and existing.get("pos_external_id")
            and existing.get("pos_business_id") == resolved_pos_business_id
            and existing.get("pos_tenant_id") == resolved_pos_tenant_id
        )
        link_update = {
            "pos_business_id": resolved_pos_business_id,
            "pos_tenant_id": resolved_pos_tenant_id,
            "updated_at": now_ts,
        }
        await db.outlets.update_one({"id": existing["id"]}, {"$set": link_update})
        existing = {**existing, **link_update}
        if sync_to_pos and POS_CORE_API_BASE_URL and not verified_link:
            try:
                await push_admin_outlet_to_pos(existing, pos_headers={"business_id": resolved_pos_business_id, "x-tenant-id": resolved_pos_tenant_id})
                existing = await db.outlets.find_one({"id": existing["id"]}, {"_id": 0})
            except HTTPException as exc:
                logger.warning("Could not sync existing default outlet to POS: %s", exc.detail)
                raise
        return existing

    outlet_doc = {
        "id": str(ObjectId()),
        "business_id": business_id,
        "name": "Main Outlet",
        "code": make_outlet_code("MAIN"),
        "address": business.get("address") or "",
        "manager_name": "",
        "phone": business.get("phone") or "",
        "status": "active",
        "source": "admincore-default",
        "pos_business_id": resolved_pos_business_id,
        "pos_tenant_id": resolved_pos_tenant_id,
        "created_at": now_ts,
        "updated_at": now_ts,
    }
    outlet_doc, created = await create_default_outlet_once(db.outlets, outlet_doc)
    if user and created:
        await create_audit_log(business_id, user["id"], user["email"], "created", "outlet", outlet_doc["id"], {"name": "Main Outlet", "default": True})
    if sync_to_pos and POS_CORE_API_BASE_URL:
        try:
            await push_admin_outlet_to_pos(outlet_doc, pos_headers={"business_id": resolved_pos_business_id, "x-tenant-id": resolved_pos_tenant_id})
            outlet_doc = await db.outlets.find_one({"id": outlet_doc["id"]}, {"_id": 0})
        except HTTPException as exc:
            logger.warning("Could not sync default outlet to POS: %s", exc.detail)
            raise
    return {k: v for k, v in outlet_doc.items() if k != "_id"}

async def provision_admin_business_to_pos(business_id: str) -> Optional[dict]:
    if not POS_CORE_API_BASE_URL or not business_id:
        return None
    business = await db.businesses.find_one({"id": business_id}, {"_id": 0})
    if not business:
        return None
    pos_business_id = business.get("pos_external_id") or business["id"]
    tenant_id = business.get("pos_tenant_id") or f"admincore-{business['id']}"
    payload = {
        "id": pos_business_id,
        "business_id": pos_business_id,
        "tenantId": tenant_id,
        "tenant_id": tenant_id,
        "name": business.get("name") or "AdminCore Business",
        "type": business.get("type") or "restaurant",
        "plan": business.get("plan") or "starter",
        "status": business.get("status") or "active",
    }
    # Both applications have different plan catalogs. Send the actual grants,
    # rather than letting POS silently substitute its own starter defaults.
    payload.update(pos_entitlement_payload(await get_business_entitlements(business_id)))
    result = await pos_core_session_request("POST", "admincore/tenants", json=payload, use_login=False)
    created = result.get("data", result) if isinstance(result, dict) else None
    created_business = created.get("business", created) if isinstance(created, dict) else None
    if not isinstance(created_business, dict):
        raise HTTPException(status_code=502, detail="POS provisioning returned no business identity")
    returned_id = created_business.get("id") or created_business.get("business_id")
    returned_tenant = created_business.get("tenantId") or created_business.get("tenant_id")
    if str(returned_id or "") != str(pos_business_id) or str(returned_tenant or "") != str(tenant_id):
        raise HTTPException(status_code=502, detail="POS provisioning returned a different business or tenant identity")
    await db.businesses.update_one(
        {"id": business_id},
        {"$set": {"pos_external_id": pos_business_id, "pos_tenant_id": tenant_id, "updated_at": datetime.now(timezone.utc).isoformat()}},
    )
    await ensure_default_outlet_for_business(business_id, sync_to_pos=False, pos_business_id=pos_business_id, pos_tenant_id=tenant_id)
    return {"business_id": pos_business_id, "tenant_id": tenant_id, "result": result}

async def verify_pos_actor_contract(headers):
    if not headers.get('x-admincore-actor-mode'):
        return
    result = await pos_core_session_request('GET', 'admincore/capabilities', extra_headers=headers, use_login=False)
    capabilities = result.get('data', result) if isinstance(result, dict) else {}
    if capabilities.get('actor_checks') != 1:
        raise HTTPException(503, 'Upgrade the POS bridge before delivering queued identity-scoped changes')


async def push_admin_user_to_pos(user_doc: dict, password: Optional[str] = None, allow_generated_password: bool = False, target_business_id: Optional[str] = None, previous_email: Optional[str] = None, changed_fields=None, command_id=None):
    business_ids = user_doc.get("business_ids") or []
    if not POS_CORE_API_BASE_URL or not business_ids:
        return None
    if not user_doc.get("email"):
        return None
    business_id = target_business_id or business_ids[0]
    if business_id not in business_ids:
        raise HTTPException(status_code=403, detail="User is not assigned to the requested POS business")
    pos_headers = await pos_headers_for_admin_business(business_id)
    pos_headers.update(user_doc.get('_pos_actor_headers') or {})
    await verify_pos_actor_contract(pos_headers)
    business = await db.businesses.find_one({"id": business_id}, {"_id": 0})
    pos_business_id = (business or {}).get("pos_external_id") or pos_headers.get("business_id") or business_id
    pos_tenant_id = (business or {}).get("pos_tenant_id") or pos_headers.get("x-tenant-id") or f"admincore-{business_id}"
    pos_outlet_id = None
    pos_link = (user_doc.get("pos_links") or {}).get(business_id) or {}
    saved_command = None
    if command_id:
        job = await db.pos_profile_jobs.find_one({'_id': user_doc['id'], 'event.operation_id': command_id}, {'event.target_commands': 1})
        saved_command = ((job or {}).get('event', {}).get('target_commands') or {}).get(business_id)
    existing_pos_user_id = pos_link.get("user_id") or (
        user_doc.get("pos_external_id") if user_doc.get("pos_business_id") == pos_business_id else None
    )
    if not saved_command and not existing_pos_user_id and previous_email:
        lookup_email = user_doc['email'] if user_doc.get('pos_creation_pending') else previous_email
        exported = await pos_bridge_request("staff", {}, business_id=business_id)
        rows = await prepare_pos_bridge_rows("staff", exported, business_id)
        matches = [row for row in rows if (row.get("email") or "").strip().lower() == lookup_email.strip().lower()]
        if len(matches) > 1:
            raise HTTPException(status_code=409, detail="Multiple POS accounts match this user in the business; repair the user link before updating")
        if matches:
            if user_doc.get('pos_creation_pending'):
                raise HTTPException(409, {'status_code': 409, 'response': {'error': {'code': 'EMAIL_EXISTS', 'message': 'This email already belongs to a POS account. Import or review that account instead of creating another identity.'}}})
            existing_pos_user_id = matches[0].get("id")
            if not existing_pos_user_id:
                raise HTTPException(status_code=502, detail="POS staff export omitted the user ID")
            # Persist the verified identity before an email change can hide it from retries.
            await db.users.update_one({"id": user_doc["id"]}, {"$set": {
                f"pos_links.{business_id}.user_id": existing_pos_user_id,
                f"pos_links.{business_id}.business_id": pos_business_id,
                f"pos_links.{business_id}.tenant_id": pos_tenant_id,
            }})
    payload = {
        "name": user_doc.get("name") or user_doc["email"].split("@")[0],
        "email": user_doc["email"],
        "role": admin_role_to_pos_role(user_doc.get("role")),
        "active": user_doc.get("status", "active") == "active",
        "profile_required": False,
        "business_id": pos_business_id,
        "businessId": pos_business_id,
        "tenant_id": pos_tenant_id,
        "tenantId": pos_tenant_id,
        "assigned_outlet_ids": [pos_outlet_id] if pos_outlet_id else [],
        "assignedOutletIds": [pos_outlet_id] if pos_outlet_id else [],
        "default_outlet_id": pos_outlet_id or "",
        "defaultOutletId": pos_outlet_id or "",
    }
    if existing_pos_user_id:
        fields = set(changed_fields) if changed_fields is not None else {'name', 'email', 'role', 'status'}
        for field, source_field in [('name', 'name'), ('email', 'email'), ('role', 'role'), ('active', 'status')]:
            if source_field not in fields:
                payload.pop(field, None)
        for field in ['profile_required', 'assigned_outlet_ids', 'assignedOutletIds', 'default_outlet_id', 'defaultOutletId']:
            payload.pop(field, None)
        if 'role' in fields:
            payload['reset_permissions_for_role'] = True
    elif not saved_command:
        outlet = await ensure_default_outlet_for_business(business_id, sync_to_pos=True,
            pos_business_id=pos_business_id, pos_tenant_id=pos_tenant_id)
        pos_outlet_id = (outlet or {}).get('pos_external_id') or (outlet or {}).get('id')
        payload.update(assigned_outlet_ids=[pos_outlet_id] if pos_outlet_id else [],
                       assignedOutletIds=[pos_outlet_id] if pos_outlet_id else [],
                       default_outlet_id=pos_outlet_id or '', defaultOutletId=pos_outlet_id or '')
    if password:
        payload["password"] = password
    elif not existing_pos_user_id:
        if not allow_generated_password:
            raise HTTPException(status_code=400, detail="Set a new password before syncing this user to POS")
        payload["password"] = secrets.token_urlsafe(10)
    if command_id:
        payload['admincore_command_id'] = command_id

    method = "PUT" if existing_pos_user_id else "POST"
    endpoint = f"admincore/staff/{existing_pos_user_id}" if existing_pos_user_id else "admincore/staff"
    if command_id:
        if not saved_command:
            candidate = {'method': method, 'endpoint': endpoint, 'payload': payload}
            row = await db.pos_profile_jobs.find_one_and_update(
                {'_id': user_doc['id'], 'event.operation_id': command_id, f'event.target_commands.{business_id}': {'$exists': False}},
                {'$set': {f'event.target_commands.{business_id}': candidate}}, return_document=ReturnDocument.AFTER)
            if row:
                saved_command = row['event']['target_commands'][business_id]
            else:
                row = await db.pos_profile_jobs.find_one({'_id': user_doc['id'], 'event.operation_id': command_id})
                saved_command = ((row or {}).get('event', {}).get('target_commands') or {}).get(business_id)
            if not saved_command:
                raise HTTPException(409, 'The profile command changed before POS dispatch; review its current status')
        method, endpoint, payload = saved_command['method'], saved_command['endpoint'], saved_command['payload']
        if payload.get('business_id') != pos_business_id or payload.get('tenant_id') != pos_tenant_id:
            raise HTTPException(409, 'The saved profile command no longer matches this business mapping')
    result = await pos_core_session_request(method, endpoint, json=payload, extra_headers=pos_headers, use_login=False)
    created = result.get("data") if isinstance(result, dict) and "data" in result else result
    pos_user_id = created.get("id") if isinstance(created, dict) else None
    created_business_id = str((created or {}).get("business_id") or (created or {}).get("businessId") or "")
    created_tenant_id = str((created or {}).get("tenant_id") or (created or {}).get("tenantId") or "")
    if not pos_user_id or created_business_id != str(pos_business_id) or created_tenant_id != str(pos_tenant_id):
        raise HTTPException(status_code=502, detail={
            "code": "POS_USER_BUSINESS_MISMATCH",
            "message": "POS linked the owner user under a different business than AdminCore requested.",
            "email": user_doc["email"],
            "created_business_id": created_business_id,
            "target_business_id": pos_business_id,
        })
    if pos_user_id:
        link_update = {
            f'pos_links.{business_id}.user_id': pos_user_id,
            f'pos_links.{business_id}.business_id': pos_business_id,
            f'pos_links.{business_id}.tenant_id': pos_tenant_id,
        }
        if isinstance(created, dict):
            for field, source in [('role', 'role'), ('permissions', 'permissions'), ('outlet_ids', 'assigned_outlet_ids')]:
                if source in created:
                    link_update[f'pos_links.{business_id}.{field}'] = normalize_pos_staff_role(created[source]) if field == 'role' else created[source]
            if 'active' in created:
                link_update[f'pos_links.{business_id}.status'] = 'active' if created['active'] else 'inactive'
        await db.users.update_one(
            {"id": user_doc["id"]},
            {"$set": {
                "pos_external_id": pos_user_id,
                "pos_business_id": pos_business_id,
                "pos_tenant_id": pos_tenant_id,
                **link_update,
                "pos_synced": True,
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }},
        )
    return result

async def push_admin_product_to_pos(product_doc: dict):
    business_id = product_doc.get("business_id")
    if not POS_CORE_API_BASE_URL or not business_id:
        return None
    pos_headers = await pos_headers_for_admin_business(business_id)
    pos_headers.update(product_doc.get('_pos_actor_headers') or {})
    await verify_pos_actor_contract(pos_headers)
    pos_business_id = pos_headers.get("business_id") or pos_headers.get("x-business-id") or business_id
    pos_tenant_id = pos_headers.get("tenant_id") or pos_headers.get("x-tenant-id") or f"admincore-{business_id}"
    linked = (product_doc.get("pos_external_id")
              and product_doc.get("pos_business_id") == pos_business_id
              and product_doc.get("pos_tenant_id") == pos_tenant_id)
    if product_doc.get("pos_external_id") and not linked:
        raise HTTPException(409, {"code": "POS_PRODUCT_SCOPE_MISMATCH", "message": "The saved product link does not match this business"})
    existing = {"id": product_doc["pos_external_id"]} if linked else None
    command = product_doc.get("pos_command") or {}
    if command:
        try:
            capabilities = await pos_core_session_request("GET", "admincore/capabilities", extra_headers=pos_headers, use_login=False)
        except HTTPException as error:
            detail = error.detail if isinstance(error.detail, dict) else {}
            if detail.get("status_code", error.status_code) != 404:
                raise
            raise HTTPException(409, {"status_code": 409, "code": "POS_PRODUCT_CONTRACT_REQUIRED", "message": "The POS bridge must be upgraded before accepting this product command"}) from None
        capabilities = capabilities.get("data", capabilities) if isinstance(capabilities, dict) else {}
        if capabilities.get("product_commands") != 1:
            raise HTTPException(409, {"status_code": 409, "code": "POS_PRODUCT_CONTRACT_REQUIRED", "message": "The POS bridge must be upgraded before accepting this product command"})
    payload = {
        "name": product_doc.get("name") or "Product",
        "price": product_doc.get("price") or 0,
        "stock": product_doc.get("stock") or 0,
        "category": product_doc.get("category") or "General",
        "active": product_doc.get("active", True),
        "admincore_product_id": "acp_" + hashlib.sha256(f"{business_id}:{product_doc['id']}".encode()).hexdigest()[:32],
        "admincore_command_id": command.get("id"),
        "expected_updated_at": command.get("source_updated_at"),
        "business_id": pos_business_id,
        "businessId": pos_business_id,
        "tenant_id": pos_tenant_id,
        "tenantId": pos_tenant_id,
    }
    if existing:
        result = await pos_core_session_request("PUT", f"admincore/products/{existing['id']}", json=payload, extra_headers=pos_headers, use_login=False)
        pos_product_id = existing["id"]
    else:
        result = await pos_core_session_request("POST", "admincore/products", json=payload, extra_headers=pos_headers, use_login=False)
        created = result.get("data") if isinstance(result, dict) and "data" in result else result
        pos_product_id = created.get("id") if isinstance(created, dict) else None
    created = result.get("data", result) if isinstance(result, dict) else None
    if (not isinstance(created, dict) or not pos_product_id or created.get("id") != pos_product_id
            or (command and not existing and pos_product_id != payload["admincore_product_id"])
            or str(created.get("business_id") or created.get("businessId") or "") != str(pos_business_id)
            or str(created.get("tenant_id") or created.get("tenantId") or "") != str(pos_tenant_id)):
        raise HTTPException(status_code=502, detail={"code": "POS_PRODUCT_SCOPE_MISMATCH", "message": "POS returned an unverified product identity"})
    if pos_product_id:
        await db.products.update_one(
            {"id": product_doc["id"]},
            {"$set": {"pos_external_id": pos_product_id, "pos_business_id": pos_business_id, "pos_tenant_id": pos_tenant_id, "pos_synced": True, "updated_at": datetime.now(timezone.utc).isoformat()}},
        )
    return result

async def delete_admin_product_from_pos(product_doc: dict):
    if not POS_CORE_API_BASE_URL or not product_doc.get("business_id") or not product_doc.get("pos_external_id"):
        return None
    pos_headers = await pos_headers_for_admin_business(product_doc["business_id"])
    pos_headers.update(product_doc.get('_pos_actor_headers') or {})
    await verify_pos_actor_contract(pos_headers)
    if product_doc.get("pos_business_id") != pos_headers.get("business_id") or product_doc.get("pos_tenant_id") != pos_headers.get("x-tenant-id"):
        raise HTTPException(409, {"status_code": 409, "message": "Product source scope does not match the selected business"})
    return await pos_core_session_request("DELETE", f"admincore/products/{product_doc['pos_external_id']}", json={"expected_updated_at": (product_doc.get("pos_command") or {}).get("source_updated_at")}, extra_headers=pos_headers, use_login=False)

async def push_admin_outlet_to_pos(outlet_doc: dict, pos_headers: Optional[dict] = None):
    business_id = outlet_doc.get("business_id")
    if not POS_CORE_API_BASE_URL or not business_id:
        return None
    pos_headers = pos_headers or await pos_headers_for_admin_business(business_id)
    pos_headers = {**pos_headers, **(outlet_doc.get('_pos_actor_headers') or {})}
    await verify_pos_actor_contract(pos_headers)
    linked = (outlet_doc.get("pos_external_id")
              and outlet_doc.get("pos_business_id") == pos_headers.get("business_id")
              and outlet_doc.get("pos_tenant_id") == pos_headers.get("x-tenant-id"))
    if outlet_doc.get("pos_external_id") and not linked:
        raise HTTPException(409, {"status_code": 409, "message": "Outlet source scope does not match the selected business"})
    existing = {"id": outlet_doc["pos_external_id"]} if linked else None
    command = outlet_doc.get("pos_command") or {}
    if command:
        try:
            capabilities = await pos_core_session_request("GET", "admincore/capabilities", extra_headers=pos_headers, use_login=False)
        except HTTPException as error:
            detail = error.detail if isinstance(error.detail, dict) else {}
            if detail.get("status_code", error.status_code) != 404:
                raise
            capabilities = {}
        capabilities = capabilities.get("data", capabilities) if isinstance(capabilities, dict) else {}
        if capabilities.get("outlet_commands") != 1:
            raise HTTPException(409, {"status_code": 409, "code": "POS_OUTLET_CONTRACT_REQUIRED", "message": "Upgrade the POS bridge before accepting this outlet command"})
    payload = {
        "name": outlet_doc.get("name") or "Outlet",
        "admincore_outlet_id": "aco_" + hashlib.sha256(f"{business_id}:{outlet_doc['id']}".encode()).hexdigest()[:32],
        "admincore_command_id": command.get("id"),
        "expected_updated_at": command.get("source_updated_at"),
        "code": outlet_doc.get("code") or make_outlet_code("OUT"),
        "location": outlet_doc.get("address") or "",
        "address": outlet_doc.get("address") or "",
        "manager_name": outlet_doc.get("manager_name") or "",
        "managerName": outlet_doc.get("manager_name") or "",
        "phone": outlet_doc.get("phone") or "",
        "status": outlet_doc.get("status") or "active",
        "business_id": pos_headers.get("business_id") or business_id,
        "tenantId": pos_headers.get("x-tenant-id") or "",
        "tenant_id": pos_headers.get("x-tenant-id") or "",
    }
    if existing:
        result = await pos_core_session_request("PUT", f"admincore/outlets/{existing['id']}", json=payload, extra_headers=pos_headers, use_login=False)
        pos_outlet_id = existing["id"]
    else:
        result = await pos_core_session_request("POST", "admincore/outlets", json=payload, extra_headers=pos_headers, use_login=False)
        created = result.get("data") if isinstance(result, dict) and "data" in result else result
        pos_outlet_id = created.get("id") if isinstance(created, dict) else None
    created = result.get("data", result) if isinstance(result, dict) else None
    if not isinstance(created, dict) or not pos_outlet_id or (command and not existing and pos_outlet_id != payload["admincore_outlet_id"]) or created.get("id") != pos_outlet_id or str(created.get("business_id") or created.get("businessId") or "") != str(payload["business_id"]) or str(created.get("tenant_id") or created.get("tenantId") or "") != str(payload["tenant_id"]):
        raise HTTPException(status_code=502, detail={"code": "POS_OUTLET_SCOPE_MISMATCH", "message": "POS returned an unverified default outlet identity"})
    if pos_outlet_id:
        await db.outlets.update_one(
            {"id": outlet_doc["id"]},
            {"$set": {
                "pos_external_id": pos_outlet_id,
                "pos_business_id": payload["business_id"],
                "pos_tenant_id": payload["tenant_id"],
                "pos_synced": True,
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }},
        )
    return result

async def delete_admin_outlet_from_pos(outlet_doc: dict):
    if not POS_CORE_API_BASE_URL or not outlet_doc.get("business_id"):
        return None
    # POS retains inactive outlets so historical sales, menus and stock references survive.
    return await push_admin_outlet_to_pos({**outlet_doc, "status": "inactive"})


def external_id_for(row: dict) -> str:
    return str(row.get("id") or row.get("_id") or row.get("external_id") or row.get("code") or row.get("trackingToken") or ObjectId())

def title_for(row: dict, fallback: str) -> str:
    return str(row.get("title") or row.get("name") or row.get("customerName") or row.get("invoiceNumber") or row.get("trackingToken") or fallback)

def bridge_error_message(error) -> str:
    if isinstance(error, dict):
        return str(error.get("message") or error.get("detail") or error.get("code") or error)
    return str(error)

def require_pos_bridge_sync_key(request: Request):
    configured_keys = [key for key in [ADMINCORE_API_KEY, POS_CORE_API_KEY] if key]
    if not configured_keys:
        raise HTTPException(status_code=503, detail="POS bridge webhook key is not configured")

    candidate = request.headers.get("x-admincore-api-key") or request.headers.get("x-api-key") or ""
    auth_header = request.headers.get("authorization") or ""
    if not candidate and auth_header.lower().startswith("bearer "):
        candidate = auth_header[7:]

    # Compare against every configured key without short-circuiting on the first mismatch.
    matches = [hmac.compare_digest(candidate.encode("utf-8"), key.encode("utf-8")) for key in configured_keys]
    if not candidate or not any(matches):
        raise HTTPException(status_code=401, detail="Invalid POS bridge webhook key")

async def get_pos_bridge_system_user() -> dict:
    user = await db.users.find_one({"role": "platform_admin", "status": {"$nin": ["inactive", "disabled"]}}, {"_id": 0, "password_hash": 0}, sort=[("created_at", 1)])
    if user:
        return user

    # Never borrow an arbitrary account: the oldest user could be tenant staff, which would both
    # misattribute bridge actions in the audit log and run them with the wrong authority.
    return {
        "id": "pos-bridge-system",
        "email": "pos-bridge@admincore.local",
        "name": "POS Bridge",
        "role": "platform_admin",
        "business_ids": [],
    }

async def record_pos_bridge_sync_run(
    resource: str,
    business_id: Optional[str],
    user: dict,
    status: str,
    count: int,
    error_count: int,
    errors: list[dict],
    started_at: str,
) -> dict:
    now_ts = datetime.now(timezone.utc).isoformat()
    doc = {
        "id": str(ObjectId()),
        "resource": resource,
        "business_id": business_id or "",
        "status": status,
        "synced_count": count,
        "error_count": error_count,
        "errors": errors[:50],
        "started_at": started_at,
        "finished_at": now_ts,
        "created_by": user["id"],
        "created_at": now_ts,
    }
    await db.pos_bridge_sync_runs.insert_one(doc)
    return {k: v for k, v in doc.items() if k != "_id"}

async def sync_bridge_business(row: dict, user: dict, now_ts: str) -> str:
    external_id = external_id_for(row)
    existing = await db.businesses.find_one({"pos_external_id": external_id}, {"_id": 0})
    incoming_tenant = row.get("tenantId") or row.get("tenant_id")
    if existing and incoming_tenant and existing.get("pos_tenant_id") and incoming_tenant != existing["pos_tenant_id"]:
        raise HTTPException(status_code=409, detail="The POS now reports a different account for this business. Check the POS link on the Businesses page before refreshing.")
    source_version = row.get('updated_at')
    if existing and source_version and existing.get('pos_source_updated_at'):
        if datetime.fromisoformat(source_version.replace('Z', '+00:00')) < datetime.fromisoformat(existing['pos_source_updated_at'].replace('Z', '+00:00')):
            return existing['id']
    name = title_for(row, "POS Business")
    doc = {
        "name": name,
        "slug": existing.get("slug") if existing else await unique_business_slug(row.get("slug") or name),
        "type": (existing or {}).get('type') or row.get("type") or "restaurant",
        "plan": (existing or {}).get("plan") or row.get("plan") or "starter",
        "status": (existing or {}).get("status") or row.get("status") or "active",
        "branding": {"primary_color": "#0055FF", **((existing or {}).get('branding') or {}), **(row.get('branding') or {}), 'business_name': name},
        "pos_external_id": external_id,
        "pos_tenant_id": row.get("tenantId") or row.get("tenant_id") or (existing or {}).get("pos_tenant_id"),
        "pos_synced": True,
        "updated_at": now_ts,
    }
    if source_version:
        doc['pos_source_updated_at'] = source_version
    profile = row.get('profile')
    if isinstance(profile, dict):
        if profile.get('business_id') != external_id or profile.get('tenant_id') != incoming_tenant:
            raise HTTPException(409, 'POS business profile identity does not match its export')
        doc['pos_profile'] = {key: value for key, value in profile.items() if key in POS_PROFILE_FIELDS}
    if existing:
        await db.businesses.update_one({"id": existing["id"], 'pos_source_updated_at': existing.get('pos_source_updated_at')}, {"$set": doc})
        return existing["id"]
    doc.update({"id": str(ObjectId()), "owner_id": user["id"], "created_at": now_ts})
    await db.businesses.insert_one(doc)
    if not is_platform_staff(user):
        await db.users.update_one({"id": user["id"]}, {"$addToSet": {"business_ids": doc["id"]}})
    await seed_business_defaults(doc["id"])
    # Imported outlets must retain their actual POS identities. The outlet import
    # will populate them; creating a synthetic default here disconnects history.
    return doc["id"]

async def local_business_id_for_pos_row(row: dict, user: dict, now_ts: str) -> Optional[str]:
    pos_business_id = row.get("business_id") or row.get("businessId")
    if not pos_business_id:
        return None
    existing = await db.businesses.find_one({"pos_external_id": str(pos_business_id)}, {"_id": 0, "id": 1})
    if existing:
        return existing["id"]
    return await sync_bridge_business(
        {
            "id": str(pos_business_id),
            "name": row.get("business_name") or row.get("businessName") or f"POS Business {str(pos_business_id)[:8]}",
            "tenantId": row.get("tenantId") or row.get("tenant_id"),
            "status": "active",
            "type": "restaurant",
            "plan": "starter",
        },
        user,
        now_ts,
    )

async def sync_bridge_outlet(row: dict, business_id: str, now_ts: str) -> str:
    await assert_pos_row_scope("outlets", row, business_id)
    external_id = external_id_for(row)
    outlet_name = title_for(row, "POS Outlet")
    outlet_code = row.get("code")
    # Names/codes are editable and need not be unique. They are not identities.
    match_terms = [{"pos_external_id": external_id}, {"external_id": external_id}]
    existing = await db.outlets.find_one(
        {
            "business_id": business_id,
            "source_alias_to": None,
            "$or": match_terms,
        },
        {"_id": 0},
    )
    if existing and existing.get("deleted_at"):
        return existing["id"]
    doc = {
        "business_id": business_id,
        "name": outlet_name,
        "code": row.get("code") or (existing.get("code") if existing else make_outlet_code("POS")),
        "address": row.get("address") or row.get("location") or "",
        "manager_name": row.get("manager_name") or row.get("managerName") or row.get("manager") or "",
        "phone": row.get("phone") or "",
        "status": row.get("status") or "active",
        "source": row.get("source") or "pos",
        "pos_business_id": row.get("business_id") or row.get("businessId") or "",
        "pos_tenant_id": row.get("tenantId") or row.get("tenant_id") or "",
        "pos_external_id": external_id,
        "pos_synced": True,
        "pos_metadata": {key: row[key] for key in ("id", "updated_at", "name", "code", "status", "location", "manager_name", "phone") if key in row},
        "source_present": True,
        "tenant_scope_status": "verified",
        "updated_at": now_ts,
    }
    if existing:
        await db.outlets.update_one({"id": existing["id"]}, {"$set": doc})
        return existing["id"]
    doc.update({"id": str(ObjectId()), "created_at": now_ts})
    await db.outlets.insert_one(doc)
    return doc["id"]

async def sync_bridge_product(row: dict, business_id: str, now_ts: str) -> str:
    await assert_pos_row_scope("products", row, business_id)
    external_id = external_id_for(row)
    product_name = title_for(row, "POS Product")
    existing = await db.products.find_one(
        {
            "business_id": business_id,
            "source_alias_to": None,
            "$or": [
                {"pos_external_id": external_id},
                {"external_id": external_id},
            ],
        },
        {"_id": 0},
    )
    doc = {
        "name": product_name,
        "price": float(row.get("price") or 0),
        "stock": int(row.get("stock") or 0),
        "category": row.get("category") or "POS Imported",
        "business_id": business_id,
        "outlet_id": row.get("outlet_id") or row.get("outletId") or "",
        "active": row.get("active", True) is not False,
        "source": "pos",
        "external_id": external_id,
        "pos_metadata": row,
        "pos_external_id": external_id,
        "pos_business_id": row.get("business_id") or row.get("businessId") or "",
        "pos_tenant_id": row.get("tenantId") or row.get("tenant_id") or "",
        "pos_synced": True,
        "source_present": True,
        "tenant_scope_status": "verified",
        "updated_at": now_ts,
    }
    if existing:
        await db.products.update_one({"id": existing["id"]}, {"$set": doc})
        return existing["id"]
    doc.update({"id": str(ObjectId()), "created_at": now_ts})
    await db.products.insert_one(doc)
    return doc["id"]

def normalize_pos_staff_role(role: str) -> str:
    normalized = (role or "staff").strip().lower().replace(" ", "_")
    if normalized in ["owner", "business_owner"]:
        return "business_owner"
    if normalized in ["manager", "admin"]:
        return "manager"
    if normalized in ["platform_admin", "support_admin"]:
        return "support_admin"
    return "staff"

def known_pos_staff_password(email: str) -> str:
    normalized = (email or "").strip().lower()
    if normalized == "owner@pos.com":
        return "admin123"
    if normalized == "cashier@pos.com":
        return "cash123"
    for prefix, base in [("manager", "manager"), ("chef", "chef"), ("waiter", "waiter")]:
        if normalized.startswith(prefix) and normalized.endswith("@pos.com"):
            number = normalized.removeprefix(prefix).removesuffix("@pos.com")
            if number.isdigit():
                return f"{base}{100 + int(number)}"
    if normalized.endswith("@test.com"):
        return "testpass123"
    return secrets.token_urlsafe(18)

async def sync_bridge_staff_user(row: dict, business_id: str, now_ts: str) -> Optional[str]:
    await assert_pos_row_scope("staff", row, business_id)
    email = (row.get("email") or "").strip().lower()
    if not email:
        return None
    external_id = external_id_for(row)
    existing = await db.users.find_one({"business_ids": business_id, "$or": [
        {f"pos_links.{business_id}.user_id": external_id},
        {"pos_external_id": external_id, "pos_business_id": pos_row_business_id(row)},
    ]}, {"_id": 0})
    email_owner = await db.users.find_one({"email": email}, {"_id": 0})
    if email_owner and (not existing or email_owner["id"] != existing["id"]):
        if email_owner.get('pos_creation_pending'):
            raise HTTPException(409, 'A pending AdminCore account cannot claim an existing POS identity by email')
        if existing or business_id not in email_owner.get("business_ids", []) or email_owner.get("role") in {"platform_admin", "support_admin"}:
            raise HTTPException(status_code=409, detail="POS staff email conflicts with another AdminCore account")
        existing = email_owner
    if existing and existing.get("role") in PLATFORM_ROLES | {"support_admin"}:
        raise HTTPException(status_code=409, detail="POS staff sync cannot modify a platform account")
    role = normalize_pos_staff_role(row.get("role"))
    status = "active" if row.get("active", True) is not False and str(row.get("status", "active")).lower() != "inactive" else "inactive"
    update = {
        "email": email,
        f"pos_links.{business_id}": {"user_id": external_id, "business_id": pos_row_business_id(row), "tenant_id": pos_row_tenant_id(row),
            "name": row.get("name") or row.get("staffName") or email.split("@")[0], "email": email,
            "role": role, "status": status, "permissions": row.get("permissions") or [],
            "last_seen_at": now_ts, "source_present": True,
            "outlet_ids": row.get("assigned_outlet_ids") or row.get("assignedOutletIds") or []},
        "name": row.get("name") or row.get("staffName") or email.split("@")[0],
        "role": role,
        "status": status,
        "pos_external_id": external_id_for(row),
        "pos_business_id": row.get("business_id") or row.get("businessId") or "",
        "pos_tenant_id": row.get("tenantId") or row.get("tenant_id") or "",
        "pos_synced": True,
        "tenant_scope_status": "verified",
        "pos_permissions": row.get("permissions") or [],
        "pos_assigned_outlet_ids": row.get("assigned_outlet_ids") or row.get("assignedOutletIds") or [],
        "updated_at": now_ts,
    }
    if existing:
        if set(existing.get("business_ids") or []) - {business_id}:
            for field in ("role", "status", "name", "email", "pos_permissions", "pos_assigned_outlet_ids", "pos_external_id", "pos_business_id", "pos_tenant_id"):
                update.pop(field, None)
        await db.users.update_one({"id": existing["id"]}, {"$set": update, "$addToSet": {"business_ids": business_id}})
        return existing["id"]
    doc = {
        "id": str(ObjectId()),
        "email": email,
        "password_hash": hash_password(secrets.token_urlsafe(32)),
        "business_ids": [business_id],
        "created_at": now_ts,
        **update,
    }
    doc["pos_links"] = {business_id: doc.pop(f"pos_links.{business_id}")}
    await db.users.insert_one(doc)
    return doc["id"]

async def ensure_pos_bridge_business(user: dict, now_ts: str) -> str:
    existing = await db.businesses.find_one({"pos_bridge_default": True}, {"_id": 0})
    if existing:
        return existing["id"]
    doc = {
        "id": str(ObjectId()),
        "name": "Connected POS Business",
        "slug": await unique_business_slug("connected-pos-business"),
        "type": "restaurant",
        "plan": "starter",
        "status": "active",
        "branding": {"primary_color": "#0055FF", "business_name": "Connected POS Business"},
        "owner_id": user["id"],
        "pos_bridge_default": True,
        "pos_synced": True,
        "created_at": now_ts,
        "updated_at": now_ts,
    }
    await db.businesses.insert_one(doc)
    if not is_platform_staff(user):
        await db.users.update_one({"id": user["id"]}, {"$addToSet": {"business_ids": doc["id"]}})
    await seed_business_defaults(doc["id"])
    await ensure_default_outlet_for_business(doc["id"], user=user, sync_to_pos=bool(POS_CORE_API_BASE_URL))
    return doc["id"]

async def local_outlet_id_for_pos_row(row: dict, business_id: str) -> str:
    pos_outlet_id = row.get("outlet_id") or row.get("outletId")
    if not pos_outlet_id or not business_id:
        return str(pos_outlet_id or "")
    existing = await db.outlets.find_one(
        {
            "business_id": business_id,
            "$or": [
                {"id": str(pos_outlet_id)},
                {"pos_external_id": str(pos_outlet_id)},
                {"external_id": str(pos_outlet_id)},
            ],
        },
        {"_id": 0, "id": 1},
    )
    return existing["id"] if existing else str(pos_outlet_id)

async def sync_bridge_pos_record(config: dict, row: dict, business_id: Optional[str], user: dict, now_ts: str) -> str:
    async with import_lease(db.pos_import_leases, business_id, 'privacy-write'):
        if config.get('mode') == 'privacy':
            await assert_pos_row_scope('privacy-erasures', row, business_id)
            return await projection_privacy().apply(row, business_id)
        return await persist_bridge_pos_record(config, row, business_id, user, now_ts)

async def persist_bridge_pos_record(config: dict, row: dict, business_id: Optional[str], user: dict, now_ts: str) -> str:
    await assert_pos_row_scope(config.get("pos_resource") or config["label"], row, business_id)
    external_id = external_id_for(row)
    collection = db[config["collection"]]
    target_business_id = business_id or row.get("business_id") or row.get("businessId") or ""
    privacy = projection_privacy()
    row = await privacy.sanitize(row, target_business_id, customer=config.get('collection') in {'pos_customers', 'pos_customer_profiles'})
    lookup_ids = [external_id]
    if row.get('privacy_erased') and config.get('collection') in {'pos_customers', 'pos_customer_profiles'}:
        # Found under any older secret's ID too, then saved under the current one (no duplicate rows).
        lookup_ids = privacy.erased_ids(external_id)
        external_id = lookup_ids[0]
    target_outlet_id = await local_outlet_id_for_pos_row(row, target_business_id)
    existing = await collection.find_one({"business_id": target_business_id, "pos_external_id": {"$in": lookup_ids}}, {"_id": 0})
    status = str(row.get("status") or "active").lower()
    doc = {
        "title": title_for(row, config["label"]),
        "business_id": target_business_id,
        "outlet_id": target_outlet_id,
        "status": status,
        "category": row.get("category") or row.get("channel") or row.get("type") or row.get("source") or config["label"],
        "owner_name": row.get("owner_name") or row.get("customerName") or row.get("customer_name") or row.get("guest_name") or row.get("staffName") or row.get("requestedBy") or row.get("table_number") or "",
        "contact": row.get("contact") or row.get("phone") or row.get("customer_phone") or row.get("trackingToken") or row.get("invoiceNumber") or row.get("reservation_id") or row.get("code") or "",
        "amount": float(next((row[key] for key in ("total", "amount", "guest_count", "party_size", "stock", "count") if row.get(key) is not None and row[key] != ""), 0)),
        "due_date": row.get("due_date") or row.get("reservation_time") or row.get("reserved_at") or row.get("booking_date") or row.get("requiredBy") or "",
        "notes": row.get("notes") or row.get("special_requests") or "",
        "metadata": row,
        "resource": config.get("pos_resource") or config["label"],
        "pos_external_id": external_id,
        "pos_business_id": row.get("business_id") or row.get("businessId") or "",
        "pos_tenant_id": row.get("tenantId") or row.get("tenant_id") or "",
        "pos_synced": True,
        "source_present": True,
        "tenant_scope_status": "verified",
        "created_by": user["id"],
        "created_at": row.get("created_at") or row.get("createdAt") or (existing or {}).get("created_at") or now_ts,
        "updated_at": now_ts,
    }
    if row.get('privacy_erased'):
        doc.update(privacy_erased=True, contact=None, owner_name='Erased customer', notes=None)
        if config.get('collection') in {'pos_customers', 'pos_customer_profiles'}:
            doc.update(title='Erased customer', source_present=False)
    if config.get('collection') == 'pos_bills':
        doc['invoice_number'] = row.get('invoice_number') or row.get('invoiceNumber')
        doc['title'] = doc['invoice_number'] or f'Bill {external_id}'
    if config.get('collection') == 'pos_customers' and 'total_spent' in row:
        doc['amount'] = float(row['total_spent']) if row['total_spent'] is not None else None
        doc['currency'] = row.get('currency')
    if existing:
        await collection.update_one({"id": existing["id"]}, {"$set": doc})
        return existing["id"]
    doc["id"] = str(ObjectId())
    await collection.insert_one(doc)
    return doc["id"]

async def reconcile_complete_pos_snapshot(resource, config, payload, synced, errors, business_id, now_ts):
    supported = set(OPERATIONS) | {"products", "outlets", "orders", "bills", "customers", "staff-shifts", "inventory", "kitchen-tickets", "qr-ordering", "central-kitchen",
                                 "hardware-printers"}  # real printer agents since POS export_contract 2
    if resource not in supported or errors or not business_id:
        return
    pagination = payload.get("meta", {}).get("pagination") if isinstance(payload, dict) else None
    if (not isinstance(pagination, dict) or pagination.get("has_more") or pagination.get("strategy") not in {"bounded-id-v1", "frozen-snapshot-v1"}
            or pagination.get("complete_scope") is not True or payload.get("meta", {}).get("complete_snapshot") is not True):
        return  # Never infer removal from an old/truncated export contract.
    scope = await expected_pos_scope_for_business(business_id)
    if resource == 'staff-shifts':
        from pos_membership_reconciliation import reconcile_staff_memberships
        await reconcile_staff_memberships(db.users, business_id, scope, [row['external_id'] for row in synced], now_ts)
    await reconcile_snapshot(db[config["collection"]], business_id=business_id, scope=scope,
        external_ids=[row["external_id"] for row in synced], now=now_ts)
    from pos_reconciliation import reconcile_import_failures
    await reconcile_import_failures(db['pos_change_jobs'], business_id, resource, now_ts, scope)


def is_pos_bridge_key_request(request: Request) -> bool:
    return bool(request.headers.get("x-admincore-api-key") or request.headers.get("x-api-key"))

async def get_pos_bridge_request_user(request: Request) -> dict:
    if is_pos_bridge_key_request(request):
        require_pos_bridge_sync_key(request)
        return await get_pos_bridge_system_user()
    return await get_current_user(request)
@pos_bridge_router.get("/config")
async def get_pos_bridge_config(request: Request):
    platform_view = True
    if is_pos_bridge_key_request(request):
        require_pos_bridge_sync_key(request)
    else:
        platform_view = is_platform_staff(await get_current_user(request))
    if not platform_view:
        # Tenant users only need to know whether POS is reachable, not internal service addresses or env names.
        return {"configured": bool(POS_CORE_API_BASE_URL), "retry_after_seconds": pos_rate_limit_seconds_remaining()}
    return {
        "configured": bool(POS_CORE_API_BASE_URL),
        "base_url": POS_CORE_API_BASE_URL,
        "api_key_configured": bool(POS_CORE_API_KEY),
        "owner_login_configured": bool(POS_CORE_OWNER_EMAIL and POS_CORE_OWNER_PASSWORD),
        "retry_after_seconds": pos_rate_limit_seconds_remaining(),
        "env": {
            "base_url": "POS_CORE_API_BASE_URL",
            "api_key": "POS_CORE_API_KEY",
            "owner_email": "POS_CORE_OWNER_EMAIL",
            "owner_password": "POS_CORE_OWNER_PASSWORD",
        },
    }

@pos_bridge_router.get("/resources")
async def list_pos_bridge_resources(request: Request, business_id: Optional[str] = Query(None)):
    user = await get_pos_bridge_request_user(request)
    await validate_pos_admin_business(user, business_id)
    await require_pos_bridge_access(user, business_id)
    rows = []
    for key, config in POS_BRIDGE_RESOURCES.items():
        if config.get('internal_only'):
            continue
        try:
            authorized = await pos_read_filter(user, business_id, key)
        except HTTPException as exc:
            if exc.status_code == 403:
                continue
            raise
        count_query = {}
        sync_query = {"resource": key, "business_id": business_id or ""}
        if business_id:
            if config["collection"] == "businesses":
                count_query = {"id": business_id}
            elif config["collection"] == "users":
                count_query = {"business_ids": business_id}
            else:
                count_query = {"business_id": business_id}
        elif not is_platform_staff(user):
            sync_query["business_id"] = {"$in": user.get("business_ids", [])}
            if config["collection"] == "businesses":
                count_query = {"id": {"$in": user.get("business_ids", [])}}
            elif config["collection"] == "users":
                count_query = {"business_ids": {"$in": user.get("business_ids", [])}}
            else:
                count_query = {"business_id": {"$in": user.get("business_ids", [])}}
        if config["collection"] not in {"businesses", "users"}:
            count_query = {"$and": [authorized, count_query]}
        last_sync = await db.pos_bridge_sync_runs.find_one(sync_query, {"_id": 0}, sort=[("created_at", -1)])
        rows.append({
            "key": key,
            "label": config["label"],
            "endpoint": config["endpoint"],
            "endpoint_candidates": config.get("endpoint_candidates") or [config["endpoint"]],
            "collection": config["collection"],
            "mode": config["mode"],
            "local_count": await db[config["collection"]].count_documents(count_query),
            "last_sync": last_sync,
        })
    return rows

@pos_bridge_router.get("/proxy/{resource}")
async def proxy_pos_bridge_resource(resource: str, request: Request, business_id: Optional[str] = Query(None)):
    user = await get_pos_bridge_request_user(request)
    if pos_bridge_resource(resource).get('internal_only'):
        require_platform_permission(user, 'privacy.read')
    if not business_id and not is_platform_staff(user):
        raise HTTPException(status_code=400, detail="Choose a business first")
    await validate_pos_admin_business(user, business_id)
    await require_pos_bridge_access(user, business_id)
    await pos_read_filter(user, business_id, resource)
    params = {}
    payload = await pos_bridge_request(resource, params, business_id=business_id)
    rows = await validate_pos_rows_for_business(resource, await prepare_pos_bridge_rows(resource, payload, business_id), business_id)
    if not is_platform_staff(user):
        business = await db.businesses.find_one({"id": business_id}, {"_id": 0})
        outlets = tenant_read_scope(user, business_id, resource, local_owner=(business or {}).get("owner_id") == user.get("id"))
        if outlets:
            rows = [row for row in rows if (row.get("outlet_id") or row.get("outletId") or (row.get("metadata") or {}).get("outlet_id")) in outlets]
        payload = None
    return {"resource": resource, "rows": rows, "raw": payload}

_POS_EXPORTS_CACHE: dict = {}


async def pos_exports_resource(resource: str, config: dict, business_id: Optional[str]) -> bool:
    """Contract section 5: when the POS advertises its exports, AdminCore requests only those. A POS that does not
    advertise them (older versions), or a capability check that fails, keeps the previous behaviour."""
    endpoint = str(config.get("endpoint") or "")
    if not business_id or not endpoint.startswith("sync/export/"):
        return True
    cached = _POS_EXPORTS_CACHE.get(business_id)
    if not cached or time.monotonic() - cached[0] > 120:
        try:
            headers = await pos_headers_for_admin_business(business_id)
            result = await pos_core_session_request("GET", "admincore/capabilities", extra_headers=headers, use_login=False)
            capabilities = result.get("data", result) if isinstance(result, dict) else {}
            exports = capabilities.get("exports")
            cached = (time.monotonic(), set(exports) if isinstance(exports, list) else None)
        except HTTPException:
            return True
        _POS_EXPORTS_CACHE[business_id] = cached
    exports = cached[1]
    return exports is None or endpoint.removeprefix("sync/export/") in exports


def pos_resource_not_provided(exc: HTTPException) -> bool:
    """True when the POS answered that it does not export this resource (400 UNSUPPORTED_SYNC_RESOURCE)."""
    return exc.status_code == 400 and "UNSUPPORTED_SYNC_RESOURCE" in json.dumps(exc.detail, default=str)


async def record_pos_resource_not_provided(resource, config, business_id, user, now_ts):
    """The POS stopped exporting this area (it used to send placeholder rows). Hide what was imported earlier and
    record an honest "not provided" run, instead of a failure that would be retried forever."""
    await db[config["collection"]].update_many(
        {"business_id": business_id, "source_present": {"$ne": False}},
        {"$set": {"source_present": False, "source_removed_reason": "not_provided_by_pos", "source_removed_at": now_ts}})
    sync_run = await record_pos_bridge_sync_run(resource, business_id, user, "not_provided", 0, 0, [], now_ts)
    return {"resource": resource, "synced": [], "errors": [], "count": 0, "error_count": 0,
            "status": "not_provided", "sync_run": sync_run}


@pos_bridge_router.post("/sync/{resource}")
async def sync_pos_bridge_resource(resource: str, request: Request, business_id: Optional[str] = Query(None)):
    user = await get_pos_bridge_request_user(request)
    await validate_pos_admin_business(user, business_id)
    await pos_read_filter(user, business_id, resource)
    pos_bridge_resource(resource)
    if not isinstance(business_id, str) or not business_id:
        raise HTTPException(400, "Select a business before syncing")
    async with import_lease(db.pos_import_leases, business_id, resource):
        return await perform_manual_pos_import(resource, request, business_id)


async def perform_manual_pos_import(resource: str, request: Request, business_id: Optional[str]):
    user = await get_pos_bridge_request_user(request)
    if not business_id and not is_platform_staff(user):
        raise HTTPException(status_code=400, detail="Choose a business first")
    await validate_pos_admin_business(user, business_id)
    await require_pos_bridge_access(user, business_id)
    config = pos_bridge_resource(resource)
    now_ts = datetime.now(timezone.utc).isoformat()
    local_business_id = business_id
    params = {}
    await cleanup_mismatched_pos_imports(resource, local_business_id)
    if not await pos_exports_resource(resource, config, local_business_id):
        return await record_pos_resource_not_provided(resource, config, local_business_id, user, now_ts)
    try:
        payload = await pos_bridge_request(resource, params, business_id=local_business_id)
    except HTTPException as exc:
        if pos_resource_not_provided(exc):
            return await record_pos_resource_not_provided(resource, config, local_business_id, user, now_ts)
        detail = compact_bridge_error_detail(exc.detail)
        errors = [{"resource": resource, "reason": bridge_error_message(detail), "detail": detail}]
        sync_run = await record_pos_bridge_sync_run(resource, local_business_id, user, "failed", 0, 1, errors, now_ts)
        await create_audit_log(local_business_id, user["id"], user["email"], "sync_failed", f"pos_bridge:{resource}", None, {"errors": errors})
        raise HTTPException(status_code=exc.status_code, detail={**detail, "sync_run": sync_run}) from exc
    rows = await validate_pos_rows_for_business(resource, await prepare_pos_bridge_rows(resource, payload, local_business_id), local_business_id)
    synced = []
    errors = []
    for row in rows:
        try:
            if config["mode"] == "core" and resource == "businesses":
                synced_id = await sync_bridge_business(row, user, now_ts)
            elif config["mode"] == "core" and resource == "outlets":
                target_business_id = local_business_id or await local_business_id_for_pos_row(row, user, now_ts) or await ensure_pos_bridge_business(user, now_ts)
                if not target_business_id:
                    raise ValueError("business_id is required to sync outlets")
                synced_id = await sync_bridge_outlet(row, target_business_id, now_ts)
            elif config["mode"] == "core" and resource == "products":
                target_business_id = local_business_id or await local_business_id_for_pos_row(row, user, now_ts) or await ensure_pos_bridge_business(user, now_ts)
                if not target_business_id:
                    raise ValueError("business_id is required to sync products")
                synced_id = await sync_bridge_product(row, target_business_id, now_ts)
            elif config["mode"] == "qr_codes":
                target_business_id = local_business_id or await local_business_id_for_pos_row(row, user, now_ts) or await ensure_pos_bridge_business(user, now_ts)
                if not target_business_id:
                    raise ValueError("business_id is required to sync QR codes")
                qr_doc = {
                    "id": str(ObjectId()),
                    "name": title_for(row, "POS QR Code"),
                    "type": "dynamic",
                    "target_url": row.get("target_url") or row.get("url") or f"{POS_CORE_API_BASE_URL}/qr/{row.get('token') or external_id_for(row)}",
                    "business_id": target_business_id,
                    "outlet_id": row.get("outlet_id") or row.get("outletId") or "",
                    "qr_restaurant_id": row.get("tableId") or "",
                    "description": "Synced from POS project",
                    "status": "active" if row.get("active", True) else "inactive",
                    "token": row.get("token") or secrets.token_urlsafe(12),
                    "scan_count": int(row.get("scanCount") or 0),
                    "last_scan_at": row.get("lastScannedAt"),
                    "created_by": user["id"],
                    "source": "pos-bridge",
                    "external_id": external_id_for(row),
                    "created_at": now_ts,
                    "updated_at": now_ts,
                }
                existing = await db.qr_codes.find_one({"source": "pos-bridge", "external_id": qr_doc["external_id"]}, {"_id": 0})
                if existing:
                    synced_id = existing["id"]
                    await db.qr_codes.update_one({"id": synced_id}, {"$set": {k: v for k, v in qr_doc.items() if k not in ["id", "created_at"]}})
                else:
                    synced_id = qr_doc["id"]
                    await db.qr_codes.insert_one(qr_doc)
            else:
                target_business_id = local_business_id or await local_business_id_for_pos_row(row, user, now_ts) or await ensure_pos_bridge_business(user, now_ts)
                synced_id = await sync_bridge_pos_record(config, row, target_business_id, user, now_ts)
                if resource in ["staff", "staff-shifts"]:
                    await sync_bridge_staff_user(row, target_business_id, now_ts)
            synced.append({"external_id": external_id_for(row), "local_id": synced_id})
        except Exception as exc:
            errors.append({"external_id": external_id_for(row), "reason": str(exc)})
    await reconcile_complete_pos_snapshot(resource, config, payload, synced, errors, local_business_id, now_ts)
    status = "success" if not errors else ("partial" if synced else "failed")
    sync_run = await record_pos_bridge_sync_run(resource, local_business_id, user, status, len(synced), len(errors), errors, now_ts)
    await create_audit_log(local_business_id, user["id"], user["email"], "synced" if status != "failed" else "sync_failed", f"pos_bridge:{resource}", None, {"synced": len(synced), "errors": len(errors), "status": status})
    return {"resource": resource, "synced": synced, "errors": errors, "count": len(synced), "error_count": len(errors), "status": status, "sync_run": sync_run}

async def sync_pos_bridge_resource_for_system(resource: str, business_id: Optional[str], user: dict):
    async with import_lease(db.pos_import_leases, business_id, resource):
        return await import_pos_snapshot(resource, business_id, user)


async def import_pos_snapshot(resource: str, business_id: Optional[str], user: dict):
    config = pos_bridge_resource(resource)
    now_ts = datetime.now(timezone.utc).isoformat()
    local_business_id = business_id
    await cleanup_mismatched_pos_imports(resource, local_business_id)
    if not await pos_exports_resource(resource, config, local_business_id):
        return await record_pos_resource_not_provided(resource, config, local_business_id, user, now_ts)
    try:
        payload = await pos_bridge_request(resource, {}, business_id=local_business_id)
    except HTTPException as exc:
        if pos_resource_not_provided(exc):
            return await record_pos_resource_not_provided(resource, config, local_business_id, user, now_ts)
        detail = compact_bridge_error_detail(exc.detail)
        errors = [{"resource": resource, "reason": bridge_error_message(detail), "detail": detail}]
        sync_run = await record_pos_bridge_sync_run(resource, local_business_id, user, "failed", 0, 1, errors, now_ts)
        raise HTTPException(
            status_code=exc.status_code,
            detail={**detail, "sync_run": sync_run},
        ) from exc

    rows = await validate_pos_rows_for_business(resource, await prepare_pos_bridge_rows(resource, payload, local_business_id), local_business_id)
    synced = []
    errors = []
    for row in rows:
        try:
            if config["mode"] == "core" and resource == "businesses":
                synced_id = await sync_bridge_business(row, user, now_ts)
            elif config["mode"] == "core" and resource == "outlets":
                target_business_id = local_business_id or await local_business_id_for_pos_row(row, user, now_ts) or await ensure_pos_bridge_business(user, now_ts)
                if not target_business_id:
                    raise ValueError("business_id is required to sync outlets")
                synced_id = await sync_bridge_outlet(row, target_business_id, now_ts)
            elif config["mode"] == "core" and resource == "products":
                target_business_id = local_business_id or await local_business_id_for_pos_row(row, user, now_ts) or await ensure_pos_bridge_business(user, now_ts)
                if not target_business_id:
                    raise ValueError("business_id is required to sync products")
                synced_id = await sync_bridge_product(row, target_business_id, now_ts)
            else:
                target_business_id = local_business_id or await local_business_id_for_pos_row(row, user, now_ts) or await ensure_pos_bridge_business(user, now_ts)
                synced_id = await sync_bridge_pos_record(config, row, target_business_id, user, now_ts)
                if resource in ["staff", "staff-shifts"]:
                    await sync_bridge_staff_user(row, target_business_id, now_ts)
            synced.append({"external_id": external_id_for(row), "local_id": synced_id})
        except Exception as exc:
            errors.append({"external_id": external_id_for(row), "reason": str(exc)})

    await reconcile_complete_pos_snapshot(resource, config, payload, synced, errors, local_business_id, now_ts)
    status = "success" if not errors else ("partial" if synced else "failed")
    sync_run = await record_pos_bridge_sync_run(resource, local_business_id, user, status, len(synced), len(errors), errors, now_ts)
    return {"resource": resource, "synced": synced, "errors": errors, "count": len(synced), "error_count": len(errors), "status": status, "sync_run": sync_run}

@pos_bridge_router.post("/sync-status")
async def receive_pos_bridge_sync_status(request: Request):
    require_pos_bridge_sync_key(request)
    payload = await request.json()
    resource = str(payload.get("resource") or "").strip().lower()
    if resource in ["billing", "bill", "invoice", "invoices"]:
        resource = "bills"
    if resource in ["users", "user", "staffs"]:
        resource = "staff"
    if resource in ["table", "dining-tables", "table-management"]:
        resource = "tables"
    if resource in ["reservation", "table-reservations"]:
        resource = "reservations"
    resource = {"staff": "staff-shifts", "kot": "kitchen-tickets", "qr": "qr-ordering"}.get(resource, resource)
    if resource not in POS_BRIDGE_RESOURCES:
        raise HTTPException(status_code=400, detail=f"Unknown POS area: {resource}")

    user = await get_pos_bridge_system_user()
    now_ts = datetime.now(timezone.utc).isoformat()
    business_id = payload.get("admincore_business_id") or payload.get("local_business_id")
    if not business_id:
        # A delayed webhook must not invent a business from a deleted POS test
        # fixture or an unverified tenant. Discovery/import is an explicit step.
        mapped = await db.businesses.find_one({
            "pos_external_id": str(payload.get("business_id") or ""),
            "pos_tenant_id": str(payload.get("tenant_id") or ""),
        }, {"_id": 0, "id": 1})
        business_id = mapped["id"] if mapped else None

    if not business_id:
        raise HTTPException(status_code=409, detail="POS business mapping is required before sync")
    scope = await expected_pos_scope_for_business(business_id)
    validate_pos_row_scope(resource, payload, scope)
    event_id = str(payload.get("id") or "").strip()
    if not event_id or len(event_id) > 200:
        raise HTTPException(status_code=400, detail="A stable POS event ID is required")
    try:
        event = {key: payload.get(key) for key in ["action", "record_id", "changed_at"]}
        if event["action"] == "deleted" and (not isinstance(event["record_id"], str) or not event["record_id"] or len(event["record_id"]) > 200):
            raise HTTPException(status_code=400, detail="Deleted events require a stable POS record ID")
        result = await pos_sync_worker.enqueue(event_id, resource, business_id, event=event)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {
        "accepted": True,
        "message": "POS change notification durably queued",
        "resource": resource,
        "business_id": business_id,
        "result": result,
    }

async def process_pos_change(resource, business_id, event=None):
    if resource == "tenant-entitlements":
        business = await db.businesses.find_one({"id": business_id}, {"_id": 0})
        if not business or not business.get("pos_external_id") or not business.get("pos_tenant_id"):
            raise ValueError("Business must have a verified POS mapping before entitlement sync")
        entitlements = await get_business_entitlements(business_id)
        if entitlements.get("subscription_active") is False:
            # Lifecycle sync enforces suspended/read-only access. Retain the last
            # feature set so expired customers can still read their history.
            return {"status": "success", "error_count": 0, "skipped": "inactive_subscription"}
        payload = pos_entitlement_payload(entitlements)
        headers = await pos_headers_for_admin_business(business_id)
        await pos_core_session_request("PUT", f"admincore/tenants/{business['pos_external_id']}/subscription",
                                       json=payload, extra_headers=headers, use_login=False)
        await db.businesses.update_one({"id": business_id}, {"$set": {
            "pos_entitlements_applied": payload,
            "pos_entitlements_synced_at": datetime.now(timezone.utc).isoformat(),
        }})
        return {"status": "success", "error_count": 0}
    user = await get_pos_bridge_system_user()
    result = await sync_pos_bridge_resource_for_system(resource, business_id, user)
    if result.get("status") == "not_provided":  # a finished job, not a failure to retry
        return {**result, "status": "success", "outcome": "not_provided"}
    if result.get("error_count") or result.get("status") != "success":
        return result
    if event and event.get("action") == "snapshot":
        return result
    if event and event.get("action") == "deleted" and resource in set(POS_BRIDGE_RESOURCES) - {"businesses", "staff-shifts"}:
        external_id = event["record_id"]
        # A delayed delete must not remove a record that currently exists in POS.
        if external_id not in {row.get("external_id") for row in result.get("synced", [])}:
            scope = await expected_pos_scope_for_business(business_id)
            collection = db[pos_bridge_resource(resource)["collection"]]
            await collection.update_many({
                "business_id": business_id, "pos_business_id": scope["business_id"],
                "pos_tenant_id": scope["tenant_id"], "pos_external_id": external_id,
            }, {"$set": {"source_present": False, "source_removed_at": datetime.now(timezone.utc).isoformat()}})

    dependencies = {
        "tips": ["tip-payouts"], "payroll": ["payslips"], "customer-profiles": ["loyalty-ledger"],
        "gift-cards": ["gift-card-transactions"], "marketing": ["marketing-delivery"],
        "bills": ["payments", "customers", "reports", "products", "inventory"],
        "orders": ["kitchen-tickets", "customers", "reports"],
        "payments": ["reports"],
        "inventory": ["reports"],
    }
    for dependent in dependencies.get(resource, []):
        dependent_result = await sync_pos_bridge_resource_for_system(dependent, business_id, user)
        if dependent_result.get("error_count") or dependent_result.get("status") != "success":
            return dependent_result
    return result

async def pos_profile_worker_ready():
    return pos_rate_limit_seconds_remaining() == 0


async def pos_import_worker_ready():
    if pos_rate_limit_seconds_remaining() > 0:
        return False
    # Credential writes get the next request window before background imports.
    pending = await db.pos_profile_jobs.find_one(
        {"status": {"$in": ["pending", "running", "retrying"]}}, {"_id": 1})
    return pending is None

async def pos_privacy_worker_ready():
    return pos_rate_limit_seconds_remaining() <= 0


pos_sync_worker = PosSyncWorker(db.pos_change_jobs, process_pos_change, ready=pos_import_worker_ready, timeout_seconds=900)
pos_privacy_worker = PosSyncWorker(db.pos_change_jobs, process_pos_change, ready=pos_privacy_worker_ready, resources=('privacy-erasures',))
async def queued_pos_actor_headers(intent, business_id, resource):
    """Recheck the initiating identity at delivery; POS also checks its live membership.

    A denied header still permits POS to acknowledge an identical committed receipt,
    but never authorizes a new write after an unknown-outcome retry.
    """
    denied = {'x-admincore-actor-mode': 'denied'}
    actor = await db.users.find_one({'id': intent.get('delivery_actor_id') or intent.get('actor_id')}, {'_id': 0})
    if not actor or actor.get('status') != 'active' or actor.get('pos_creation_pending'):
        return denied
    if is_platform_staff(actor):
        if not has_platform_permission(actor, 'users.write' if resource == 'staff' else 'pos.write'):
            return denied
        changes = intent.get('changes') or {}
        if changes.get('role') and not can_assign_role(actor, changes['role']):
            return denied
        if 'business_ids' in changes and actor.get('role') != 'platform_admin':
            return denied
        return {'x-admincore-actor-mode': 'platform'}
    owner_required = resource == 'staff' and intent.get('operation') != 'create'
    try:
        await require_business_management(actor, business_id, owner_only=owner_required,
            target_role=(intent.get('changes') or {}).get('role') if resource == 'staff' else None)
        tenant_read_scope(actor, business_id, 'staff-shifts' if resource == 'staff' else resource)
    except HTTPException:
        return denied
    link = (actor.get('pos_links') or {}).get(business_id) or {}
    if not link.get('user_id'):
        return denied
    return {'x-admincore-actor-mode': 'tenant', 'x-admincore-actor-id': link['user_id'],
            'x-admincore-owner-required': str(owner_required).lower()}


pos_profile_updates = PosProfileUpdates(db, push_admin_user_to_pos, create_audit_log, ready=pos_profile_worker_ready, authorize=queued_pos_actor_headers)
pos_product_commands = ProductCommands(db, push_admin_product_to_pos, delete_admin_product_from_pos, create_audit_log, ready=pos_import_worker_ready, authorize=queued_pos_actor_headers)
pos_outlet_commands = ProductCommands(db, push_admin_outlet_to_pos, delete_admin_outlet_from_pos, create_audit_log,
    ready=pos_import_worker_ready, resource="outlets", fields=("name", "code", "manager_name", "phone", "status"), authorize=queued_pos_actor_headers)


ENTITLEMENT_RETRY_COOLDOWN_SECONDS = int(os.environ.get("POS_ENTITLEMENT_RETRY_COOLDOWN_SECONDS", "900"))


def entitlement_retry_due(job: dict, now: Optional[datetime] = None) -> bool:
    """A plan change must reach the POS even after an outage longer than one retry budget: a failed delivery is
    tried again once the cool-down has passed since it gave up."""
    finished = job.get("finished_at") or job.get("updated_at")
    try:
        finished_at = datetime.fromisoformat(str(finished).replace("Z", "+00:00"))
    except ValueError:
        return True
    if finished_at.tzinfo is None:
        finished_at = finished_at.replace(tzinfo=timezone.utc)
    return ((now or datetime.now(timezone.utc)) - finished_at).total_seconds() >= ENTITLEMENT_RETRY_COOLDOWN_SECONDS


async def reconcile_pos_entitlements():
    """Persist changed grants for the durable worker; never provision unknown tenants."""
    if not POS_CORE_API_BASE_URL:
        return
    async for business in db.businesses.find({"pos_external_id": {"$exists": True}, "pos_tenant_id": {"$exists": True}}, {"_id": 0}):
        if not business.get("pos_external_id") or not business.get("pos_tenant_id"):
            continue
        entitlements = await get_business_entitlements(business["id"])
        if entitlements.get("subscription_active") is False:
            continue
        payload = pos_entitlement_payload(entitlements)
        if payload != business.get("pos_entitlements_applied"):
            previous = await db.pos_change_jobs.find_one({"_id": f"pos-snapshot:{business['id']}:tenant-entitlements"})
            if previous and previous.get("status") == "failed" and not entitlement_retry_due(previous):
                continue  # Keep the failure visible; it is retried after a cool-down, not in a tight loop.
            await pos_sync_worker.enqueue_snapshot("tenant-entitlements", business["id"], priority=100)


async def pos_entitlement_reconciliation_worker():
    while True:
        try:
            await reconcile_pos_entitlements()
        except Exception:
            logger.exception("Could not queue POS entitlement reconciliation")
        await asyncio.sleep(30)


@pos_bridge_router.post("/entitlements/{business_id}/retry", status_code=202)
async def retry_pos_entitlements(business_id: str, request: Request):
    user = await get_current_user(request)
    require_platform_permission(user, "modules.write")
    business = await validate_business_access(user, business_id)
    if not business.get("pos_external_id") or not business.get("pos_tenant_id"):
        raise HTTPException(status_code=409, detail="Complete POS business provisioning before syncing features")
    job = await pos_sync_worker.enqueue_snapshot("tenant-entitlements", business_id, priority=100)
    return {"status": job["status"], "job_id": job["id"]}

@pos_bridge_router.get("/change-jobs")
async def list_pos_change_jobs(request: Request, business_id: Optional[str] = Query(None), snapshots_only: bool = Query(False)):
    user = await get_pos_bridge_request_user(request)
    await require_pos_bridge_access(user, business_id)
    scope = await pos_business_filter(user, business_id)
    if snapshots_only:
        scope["event.action"] = "snapshot"
    return await db.pos_change_jobs.find(scope, {"_id": 0, "lease": 0}).sort("created_at", -1).limit(100).to_list(100)

@pos_bridge_router.post("/queue/{resource}", status_code=202)
async def queue_pos_bridge_resource(resource: str, request: Request, business_id: Optional[str] = Query(None)):
    user = await get_pos_bridge_request_user(request)
    if resource == 'tenant-entitlements':
        require_platform_permission(user, 'modules.write')
    pos_bridge_resource(resource)
    if not business_id:
        raise HTTPException(status_code=400, detail="Choose a business first")
    await validate_pos_admin_business(user, business_id)
    await pos_read_filter(user, business_id, resource)
    await require_pos_bridge_access(user, business_id)
    await pos_headers_for_admin_business(business_id)
    job = await pos_sync_worker.enqueue_snapshot(resource, business_id, priority=100)
    return {"status": "queued", "business_id": business_id, "resource": resource, "job_id": job["id"]}


@pos_bridge_router.post("/sync-all", status_code=202)
async def sync_all_pos_bridge_resources(request: Request, business_id: Optional[str] = Query(None)):
    user = await get_pos_bridge_request_user(request)
    if not business_id:
        raise HTTPException(status_code=400, detail="Choose a business first")
    await validate_pos_admin_business(user, business_id)
    await require_pos_bridge_access(user, business_id)
    await pos_headers_for_admin_business(business_id)
    results = {}
    for resource in POS_BRIDGE_RESOURCES:
        if resource == 'tenant-entitlements' and not has_platform_permission(user, 'modules.write'):
            results[resource] = {'resource': resource, 'status': 'not_authorized'}
            continue
        try:
            await pos_read_filter(user, business_id, resource)
        except HTTPException as exc:
            if exc.status_code == 403:
                results[resource] = {"resource": resource, "status": "not_authorized"}
                continue
            raise
        job = await pos_sync_worker.enqueue_snapshot(resource, business_id)
        results[resource] = {"resource": resource, "job_id": job["id"], "status": job["status"]}
    return {"status": "queued", "business_id": business_id, "results": results}


# ===================================================================
# REGISTER ALL ROUTERS
# ===================================================================
api_router.include_router(auth_router)
api_router.include_router(client_router)
api_router.include_router(business_router)
api_router.include_router(outlet_router)
api_router.include_router(product_router)
api_router.include_router(qr_code_router)
api_router.include_router(module_router)
api_router.include_router(user_router)
api_router.include_router(settings_router)
api_router.include_router(ff_router)
api_router.include_router(audit_router)
api_router.include_router(integration_router)
api_router.include_router(plan_router)
api_router.include_router(subscription_router)
api_router.include_router(billing_router)
api_router.include_router(pos_admin_router)
api_router.include_router(control_center_router)
api_router.include_router(pos_bridge_router)
api_router.include_router(dashboard_router)
api_router.include_router(team_router)
app.include_router(api_router)

# ===================================================================
# SEED DATA (the plan and module lists themselves live in core/catalog.py)
# ===================================================================
async def sync_system_modules():
    now = datetime.now(timezone.utc).isoformat()
    for mod in SYSTEM_MODULES:
        await db.modules.update_one(
            {"slug": mod["slug"]},
            {
                "$set": {**mod, "updated_at": now},
                "$setOnInsert": {"id": str(ObjectId()), "created_at": now},
            },
            upsert=True,
        )

    businesses = await db.businesses.find({}, {"_id": 0, "id": 1}).to_list(1000)
    for business in businesses:
        for mod in SYSTEM_MODULES:
            await db.business_modules.update_one(
                {"business_id": business["id"], "module_slug": mod["slug"]},
                {
                    "$setOnInsert": {
                        "id": str(ObjectId()),
                        "business_id": business["id"],
                        "module_slug": mod["slug"],
                        "enabled": mod.get("is_core", False),
                        "config": mod.get("default_config", {}),
                        "created_at": now,
                    }
                },
                upsert=True,
            )

    for code, module_slug in FEATURE_TO_MODULE.items():
        await db.features.update_one(
            {"code": code},
            {
                "$set": {
                    "code": code,
                    "module_code": module_slug,
                    "feature_code": code.split(".", 1)[1] if "." in code else code,
                    "name": code.replace("_", " ").replace(".", " / ").title(),
                    "description": f"{code} entitlement",
                    "feature_type": "capability",
                    "active": True,
                    "updated_at": now,
                },
                "$setOnInsert": {"id": str(ObjectId()), "created_at": now},
            },
            upsert=True,
        )

    plan_ids = {}
    for plan_data in SEED_PLANS:
        existing = await db.plans.find_one({"slug": plan_data["slug"]}, {"_id": 0, "id": 1})
        plan_id = existing["id"] if existing else str(ObjectId())
        plan_ids[plan_data["slug"]] = plan_id
        await db.plans.update_one(
            {"slug": plan_data["slug"]},
            {
                "$set": {**plan_data, "id": plan_id, "updated_at": now},
                "$setOnInsert": {"created_at": now},
            },
            upsert=True,
        )
        await db.plan_entitlements.delete_many({"plan_id": plan_id})
        for feature_code in plan_data.get("entitlement_features", []):
            await db.plan_entitlements.insert_one({"id": str(ObjectId()), "plan_id": plan_id, "feature_code": feature_code, "enabled": True, "created_at": now})
        await db.plan_limits.delete_many({"plan_id": plan_id})
        for limit_code, value in plan_data.get("limit_codes", {}).items():
            await db.plan_limits.insert_one({"id": str(ObjectId()), "plan_id": plan_id, "limit_code": limit_code, "value": value, "created_at": now})

    legacy_enterprise = await db.plans.find_one({"slug": "enterprise", "code": {"$ne": "BUSINESS"}}, {"_id": 0, "id": 1})
    business_plan_id = plan_ids.get("business")
    if legacy_enterprise and business_plan_id:
        await db.subscriptions.update_many({"plan_id": legacy_enterprise["id"]}, {"$set": {"plan_id": business_plan_id, "plan_slug": "business", "updated_at": now}})
        await db.plans.update_one({"id": legacy_enterprise["id"]}, {"$set": {"status": "archived", "is_active": False, "updated_at": now}})

    async for sub in db.subscriptions.find({}, {"_id": 0, "id": 1, "business_id": 1, "plan_id": 1, "plan_slug": 1}):
        plan = await db.plans.find_one({"id": sub.get("plan_id")}, {"_id": 0, "id": 1, "slug": 1})
        if not plan and sub.get("plan_slug"):
            sub_plan_slug = str(sub.get("plan_slug")).lower()
            if sub_plan_slug == "enterprise":
                sub_plan_slug = "business"
            plan = await db.plans.find_one({"$or": [{"slug": sub_plan_slug}, {"code": sub_plan_slug.upper()}]}, {"_id": 0, "id": 1, "slug": 1})
        if not plan and sub.get("business_id"):
            business = await db.businesses.find_one({"id": sub["business_id"]}, {"_id": 0, "plan": 1})
            business_plan_slug = str((business or {}).get("plan") or "free").lower()
            if business_plan_slug == "enterprise":
                business_plan_slug = "business"
            plan = await db.plans.find_one({"$or": [{"slug": business_plan_slug}, {"code": business_plan_slug.upper()}]}, {"_id": 0, "id": 1, "slug": 1})
        if plan and (sub.get("plan_id") != plan["id"] or sub.get("plan_slug") != plan["slug"]):
            await db.subscriptions.update_one(
                {"id": sub["id"]},
                {"$set": {"plan_id": plan["id"], "plan_slug": plan["slug"], "updated_at": now}},
            )

    for addon in ADDON_CATALOG:
        existing = await db.addon_catalog.find_one({"code": addon["code"]}, {"_id": 0, "id": 1})
        addon_id = existing["id"] if existing else str(ObjectId())
        await db.addon_catalog.update_one(
            {"code": addon["code"]},
            {"$set": {**addon, "id": addon_id, "updated_at": now}, "$setOnInsert": {"created_at": now}},
            upsert=True,
        )
        await db.addon_entitlements.delete_many({"addon_id": addon_id})
        for feature_code in addon.get("features", []):
            await db.addon_entitlements.insert_one({"id": str(ObjectId()), "addon_id": addon_id, "feature_code": feature_code, "enabled": True, "created_at": now})
        await db.addon_limits.delete_many({"addon_id": addon_id})
        for limit_code, value in addon.get("limits", {}).items():
            await db.addon_limits.insert_one({"id": str(ObjectId()), "addon_id": addon_id, "limit_code": limit_code, "value": value, "created_at": now})

DEFAULT_ADMIN_PASSWORD = "admin123"

async def seed_data():
    production = bool(PRODUCTION_CONFIG_STATUS.get("production"))
    admin_email = os.environ.get("ADMIN_EMAIL", "admin@admin.com")
    configured_password = os.environ.get("ADMIN_PASSWORD", "")
    admin_password = configured_password or DEFAULT_ADMIN_PASSWORD

    existing_admin = await db.users.find_one({"email": admin_email})
    if existing_admin:
        # Bootstrap settings create an account once. Restarts must preserve a
        # password the administrator subsequently changed through the application.
        logger.info("Admin user verified, skipping seed")
        return

    now = datetime.now(timezone.utc).isoformat()

    if production or os.environ.get("SEED_DEMO_DATA", "true").lower() == "false":
        # Reference data and an explicit administrator, without invented businesses.
        if len(configured_password) < 12 or configured_password == DEFAULT_ADMIN_PASSWORD:
            logger.error("Refusing to create the bootstrap platform admin: set ADMIN_EMAIL and an ADMIN_PASSWORD of at least 12 characters")
            return
        # Only add reference data that is missing: a new ADMIN_EMAIL must never create a second copy of
        # every plan and module (duplicates break the unique indexes and make plan lookups ambiguous).
        for mod in SYSTEM_MODULES:
            await db.modules.update_one({"slug": mod["slug"]}, {"$setOnInsert": {**mod, "id": str(ObjectId()), "created_at": now}}, upsert=True)
        for plan_data in SEED_PLANS:
            await db.plans.update_one({"slug": plan_data["slug"]}, {"$setOnInsert": {**plan_data, "id": str(ObjectId()), "created_at": now, "updated_at": now}}, upsert=True)
        if await db.users.count_documents({"role": "platform_admin"}):
            # The first-run settings must never bring back an administrator once one exists. Otherwise changing
            # that person's email (or ADMIN_EMAIL) would, at the next restart, create a second super admin
            # with the original password and no two-step login.
            logger.info("A platform administrator already exists; not creating one from ADMIN_EMAIL")
            return
        await db.users.insert_one({"id": str(ObjectId()), "email": admin_email, "password_hash": hash_password(configured_password), "name": "Platform Admin", "role": "platform_admin", "business_ids": [], "status": "active", "created_at": now, "updated_at": now})
        logger.info("Reference catalog and platform administrator initialized")
        return

    if await db.businesses.count_documents({}) or await db.users.count_documents({}):
        # Demo restaurants are only for a completely empty database, never on top of real (or restored) data.
        logger.warning("Admin %s not found, but the database already has data: not adding demo data", admin_email)
        return
    logger.info("Seeding database with demo data...")

    # Seed system modules
    for mod in SYSTEM_MODULES:
        mod_doc = {**mod, "id": str(ObjectId()), "created_at": now}
        await db.modules.insert_one(mod_doc)

    # Create businesses
    biz1_id, biz2_id, biz3_id = str(ObjectId()), str(ObjectId()), str(ObjectId())
    businesses = [
        {"id": biz1_id, "name": "Sunrise Restaurant", "slug": "sunrise-restaurant", "type": "restaurant", "plan": "pro", "status": "active", "branding": {"primary_color": "#FF6B35", "business_name": "Sunrise Restaurant"}, "owner_id": "", "created_at": now, "updated_at": now},
        {"id": biz2_id, "name": "Urban Wellness Cafe", "slug": "urban-wellness-cafe", "type": "cafe", "plan": "starter", "status": "active", "branding": {"primary_color": "#2D9B83", "business_name": "Urban Wellness Cafe"}, "owner_id": "", "created_at": now, "updated_at": now},
        {"id": biz3_id, "name": "Metro Retail Hub", "slug": "metro-retail-hub", "type": "retail", "plan": "business", "status": "active", "branding": {"primary_color": "#6C5CE7", "business_name": "Metro Retail Hub"}, "owner_id": "", "created_at": now, "updated_at": now},
    ]
    for biz in businesses:
        await db.businesses.insert_one(biz)

    # Create users
    admin_id = str(ObjectId())
    user1_id, user2_id, user3_id = str(ObjectId()), str(ObjectId()), str(ObjectId())
    users = [
        {"id": admin_id, "email": admin_email, "password_hash": hash_password(admin_password), "name": "Platform Admin", "role": "platform_admin", "business_ids": [], "status": "active", "created_at": now, "updated_at": now},
        {"id": user1_id, "email": "john@sunrise.com", "password_hash": hash_password("password123"), "name": "John Smith", "role": "business_owner", "business_ids": [biz1_id], "status": "active", "created_at": now, "updated_at": now},
        {"id": user2_id, "email": "sarah@urban.com", "password_hash": hash_password("password123"), "name": "Sarah Wilson", "role": "manager", "business_ids": [biz2_id], "status": "active", "created_at": now, "updated_at": now},
        {"id": user3_id, "email": "mike@sunrise.com", "password_hash": hash_password("password123"), "name": "Mike Chen", "role": "staff", "business_ids": [biz1_id], "status": "active", "created_at": now, "updated_at": now},
    ]
    for u in users:
        await db.users.insert_one(u)

    # Create SaaS clients
    clients = [
        {"id": str(ObjectId()), "owner_name": "John Smith", "email": "john@sunrise.com", "phone": "+1-555-1101", "status": "active", "business_ids": [biz1_id], "notes": "Primary client owner for Sunrise Restaurant.", "created_by": admin_id, "created_at": now, "updated_at": now},
        {"id": str(ObjectId()), "owner_name": "Sarah Wilson", "email": "sarah@urban.com", "phone": "+1-555-2201", "status": "trial", "business_ids": [biz2_id], "notes": "Trial client evaluating POS and QR modules.", "created_by": admin_id, "created_at": now, "updated_at": now},
        {"id": str(ObjectId()), "owner_name": "Metro Retail Operations", "email": "ops@metroretail.example", "phone": "+1-555-3301", "status": "active", "business_ids": [biz3_id], "notes": "Enterprise retail account.", "created_by": admin_id, "created_at": now, "updated_at": now},
    ]
    for c in clients:
        await db.clients.insert_one(c)

    # Update business owners
    await db.businesses.update_one({"id": biz1_id}, {"$set": {"owner_id": user1_id}})
    await db.businesses.update_one({"id": biz2_id}, {"$set": {"owner_id": user2_id}})

    # Create outlets
    outlets = [
        {"id": str(ObjectId()), "business_id": biz1_id, "name": "Downtown Branch", "code": make_outlet_code("OUT"), "address": "123 Main St, Downtown", "phone": "+1-555-0101", "status": "active", "created_at": now, "updated_at": now},
        {"id": str(ObjectId()), "business_id": biz1_id, "name": "Airport Terminal", "code": make_outlet_code("OUT"), "address": "Airport Rd, Terminal 2", "phone": "+1-555-0102", "status": "active", "created_at": now, "updated_at": now},
        {"id": str(ObjectId()), "business_id": biz2_id, "name": "Greenpark Location", "code": make_outlet_code("OUT"), "address": "45 Park Ave, Greenpark", "phone": "+1-555-0201", "status": "active", "created_at": now, "updated_at": now},
        {"id": str(ObjectId()), "business_id": biz3_id, "name": "Central Mall Store", "code": make_outlet_code("OUT"), "address": "500 Central Blvd, Mall", "phone": "+1-555-0301", "status": "active", "created_at": now, "updated_at": now},
        {"id": str(ObjectId()), "business_id": biz3_id, "name": "Eastside Location", "code": make_outlet_code("OUT"), "address": "200 East St", "phone": "+1-555-0302", "status": "inactive", "created_at": now, "updated_at": now},
    ]
    for o in outlets:
        await db.outlets.insert_one(o)

    # Create business_modules for each business
    all_modules = await db.modules.find({}, {"_id": 0}).to_list(100)
    for biz_id in [biz1_id, biz2_id, biz3_id]:
        for mod in all_modules:
            await db.business_modules.insert_one({"id": str(ObjectId()), "business_id": biz_id, "module_slug": mod["slug"], "enabled": mod.get("is_core", False), "config": {}, "created_at": now})

    # Create feature flags
    flags = [
        {"id": str(ObjectId()), "business_id": biz1_id, "key": "online_ordering", "name": "Online Ordering", "description": "Allow customers to order online", "enabled": True, "conditions": {}, "created_at": now, "updated_at": now},
        {"id": str(ObjectId()), "business_id": biz1_id, "key": "loyalty_points", "name": "Loyalty Points", "description": "Enable loyalty point system", "enabled": True, "conditions": {}, "created_at": now, "updated_at": now},
        {"id": str(ObjectId()), "business_id": biz1_id, "key": "table_reservations", "name": "Table Reservations", "description": "Allow online table reservations", "enabled": False, "conditions": {}, "created_at": now, "updated_at": now},
        {"id": str(ObjectId()), "business_id": biz2_id, "key": "online_ordering", "name": "Online Ordering", "description": "Allow customers to order online", "enabled": True, "conditions": {}, "created_at": now, "updated_at": now},
        {"id": str(ObjectId()), "business_id": biz2_id, "key": "gift_cards", "name": "Gift Cards", "description": "Enable gift card purchases", "enabled": False, "conditions": {}, "created_at": now, "updated_at": now},
        {"id": str(ObjectId()), "business_id": biz3_id, "key": "loyalty_points", "name": "Loyalty Points", "description": "Enable loyalty point system", "enabled": True, "conditions": {}, "created_at": now, "updated_at": now},
    ]
    for f in flags:
        await db.feature_flags.insert_one(f)

    # Create settings for each business
    default_settings = [
        {"category": "general", "key": "timezone", "value": "America/New_York", "type": "select", "label": "Timezone", "description": "Business timezone"},
        {"category": "general", "key": "currency", "value": "USD", "type": "select", "label": "Currency", "description": "Default currency"},
        {"category": "general", "key": "language", "value": "en", "type": "select", "label": "Language", "description": "Default language"},
        {"category": "general", "key": "date_format", "value": "MM/DD/YYYY", "type": "select", "label": "Date Format", "description": "Display date format"},
        {"category": "notifications", "key": "email_notifications", "value": "true", "type": "boolean", "label": "Email Notifications", "description": "Send email notifications"},
        {"category": "notifications", "key": "sms_notifications", "value": "false", "type": "boolean", "label": "SMS Notifications", "description": "Send SMS notifications"},
        {"category": "notifications", "key": "push_notifications", "value": "true", "type": "boolean", "label": "Push Notifications", "description": "Browser push notifications"},
        {"category": "branding", "key": "primary_color", "value": "#0055FF", "type": "color", "label": "Primary Color", "description": "Brand primary color"},
        {"category": "branding", "key": "business_tagline", "value": "", "type": "text", "label": "Business Tagline", "description": "Short tagline or slogan"},
    ]
    for biz_id in [biz1_id, biz2_id, biz3_id]:
        for s in default_settings:
            setting_doc = {**s, "id": str(ObjectId()), "business_id": biz_id, "created_at": now}
            await db.settings.insert_one(setting_doc)

    # Create integrations
    integrations = [
        {"id": str(ObjectId()), "business_id": biz1_id, "slug": "stripe", "name": "Stripe Payments", "type": "payment", "status": "active", "config": {}, "webhook_url": "", "created_at": now, "updated_at": now},
        {"id": str(ObjectId()), "business_id": biz1_id, "slug": "sendgrid", "name": "SendGrid Email", "type": "email", "status": "inactive", "config": {}, "webhook_url": "", "created_at": now, "updated_at": now},
        {"id": str(ObjectId()), "business_id": biz2_id, "slug": "stripe", "name": "Stripe Payments", "type": "payment", "status": "active", "config": {}, "webhook_url": "", "created_at": now, "updated_at": now},
        {"id": str(ObjectId()), "business_id": biz3_id, "slug": "shopify", "name": "Shopify Sync", "type": "ecommerce", "status": "inactive", "config": {}, "webhook_url": "", "created_at": now, "updated_at": now},
    ]
    for intg in integrations:
        await db.integrations.insert_one(intg)

    # Create plans
    plan_ids = {}
    for plan_data in SEED_PLANS:
        plan_doc = {**plan_data, "id": str(ObjectId()), "created_at": now, "updated_at": now}
        await db.plans.insert_one(plan_doc)
        plan_ids[plan_data["slug"]] = plan_doc["id"]

    # Create subscriptions for each business
    biz_plan_map = {biz1_id: "pro", biz2_id: "starter", biz3_id: "business"}
    sub_now = datetime.now(timezone.utc)
    for b_id, p_slug in biz_plan_map.items():
        p_id = plan_ids[p_slug]
        sub_doc = {
            "id": str(ObjectId()), "business_id": b_id, "plan_id": p_id, "plan_slug": p_slug,
            "status": "active", "billing_cycle": "monthly",
            "current_period_start": sub_now.isoformat(),
            "current_period_end": (sub_now + timedelta(days=30)).isoformat(),
            "trial_start": None, "trial_end": None, "cancelled_at": None,
            "billing_provider": None, "billing_provider_id": None, "metadata": {},
            "created_at": now, "updated_at": now,
        }
        await db.subscriptions.insert_one(sub_doc)

    # Create some audit logs
    audit_entries = [
        {"id": str(ObjectId()), "business_id": biz1_id, "user_id": admin_id, "user_email": admin_email, "action": "created", "entity_type": "business", "entity_id": biz1_id, "details": {"name": "Sunrise Restaurant"}, "created_at": now},
        {"id": str(ObjectId()), "business_id": biz2_id, "user_id": admin_id, "user_email": admin_email, "action": "created", "entity_type": "business", "entity_id": biz2_id, "details": {"name": "Urban Wellness Cafe"}, "created_at": now},
        {"id": str(ObjectId()), "business_id": biz1_id, "user_id": user1_id, "user_email": "john@sunrise.com", "action": "toggled", "entity_type": "module", "entity_id": "pos", "details": {"enabled": True}, "created_at": now},
        {"id": str(ObjectId()), "business_id": biz1_id, "user_id": user1_id, "user_email": "john@sunrise.com", "action": "created", "entity_type": "outlet", "entity_id": None, "details": {"name": "Downtown Branch"}, "created_at": now},
    ]
    for entry in audit_entries:
        await db.audit_logs.insert_one(entry)

    # Write test credentials
    creds_path = ROOT_DIR.parent / "memory" / "test_credentials.md"
    creds_path.parent.mkdir(parents=True, exist_ok=True)
    creds_path.write_text(
        f"# Test Credentials\n\n"
        f"## Admin Account\n- Email: {admin_email}\n- Password: {admin_password}\n- Role: platform_admin\n\n"
        f"## Business Owner\n- Email: john@sunrise.com\n- Password: password123\n- Role: business_owner\n- Business: Sunrise Restaurant\n\n"
        f"## Manager\n- Email: sarah@urban.com\n- Password: password123\n- Role: manager\n- Business: Urban Wellness Cafe\n\n"
        f"## Staff\n- Email: mike@sunrise.com\n- Password: password123\n- Role: staff\n- Business: Sunrise Restaurant\n\n"
        f"## Auth Endpoints\n- POST /api/auth/login\n- POST /api/auth/register\n- GET /api/auth/me\n- POST /api/auth/logout\n- POST /api/auth/refresh\n"
    )
    logger.info("Database seeded successfully with demo data")


# ===================================================================
# STARTUP
# ===================================================================
async def repair_legacy_outlet_indexes():
    try:
        await db.command("ping")
        try:
            await db.outlets.drop_index("code_1")
            logger.info("Dropped legacy unique outlets.code index")
        except PyMongoError:
            pass

        cursor = db.outlets.find({
            "$or": [
                {"code": {"$exists": False}},
                {"code": None},
                {"code": ""},
            ]
        })
        async for outlet in cursor:
            await db.outlets.update_one(
                {"_id": outlet["_id"]},
                {"$set": {"code": make_outlet_code("OUT")}},
            )
    except PyMongoError as exc:
        logger.error("Database is not reachable during startup: %s", exc)
        raise

async def repair_missing_pos_default_outlets():
    cursor = db.businesses.find(
        {
            "$or": [
                {"pos_external_id": {"$exists": True, "$ne": ""}},
                {"pos_synced": True},
                {"pos_bridge_default": True},
            ]
        },
        {"_id": 0, "id": 1, "pos_external_id": 1, "pos_tenant_id": 1},
    )
    async for business in cursor:
        has_outlet = await db.outlets.find_one({"business_id": business["id"]}, {"_id": 0, "id": 1})
        if not has_outlet:
            await ensure_default_outlet_for_business(
                business["id"],
                sync_to_pos=False,
                pos_business_id=business.get("pos_external_id") or business["id"],
                pos_tenant_id=business.get("pos_tenant_id") or f"admincore-{business['id']}",
            )

INDEX_FAILURES: list = []

async def ensure_index(collection, keys, **options) -> bool:
    """Create one index without letting a single conflict abort every index after it."""
    try:
        await collection.create_index(keys, **options)
        return True
    except PyMongoError as exc:
        INDEX_FAILURES.append({"collection": collection.name, "keys": str(keys), "error": str(exc)[:300]})
        logger.error("Index %s on %s was not created: %s", keys, collection.name, exc)
        return False

async def ensure_unique_index(collection, field: str) -> bool:
    """Upgrade a plain index to unique only when the existing data already satisfies it.

    MongoDB will not change an index's options in place, and a unique build fails if duplicates exist, so
    duplicates are reported for manual review instead of being deleted automatically."""
    try:
        duplicate = await collection.aggregate([
            {"$match": {field: {"$exists": True}}},
            {"$group": {"_id": f"${field}", "count": {"$sum": 1}}},
            {"$match": {"count": {"$gt": 1}}},
            {"$limit": 1},
        ]).to_list(1)
        if duplicate:
            INDEX_FAILURES.append({"collection": collection.name, "keys": field, "error": "duplicate values block a unique index"})
            logger.error("%s.%s has duplicate values (for example %r); keeping a non-unique index until they are resolved",
                         collection.name, field, duplicate[0]["_id"])
            return await ensure_index(collection, field)
        existing = await collection.index_information()
        current = existing.get(f"{field}_1")
        if current and not current.get("unique"):
            await collection.drop_index(f"{field}_1")
        return await ensure_index(collection, field, unique=True)
    except PyMongoError as exc:
        logger.error("Could not verify the unique index on %s.%s: %s", collection.name, field, exc)
        return False

async def run_startup_maintenance():
    INDEX_FAILURES.clear()
    await repair_legacy_outlet_indexes()
    await sync_system_modules()
    await repair_missing_pos_default_outlets()
    await ensure_index(db.users, "email", unique=True)
    await ensure_index(db.users, "id", unique=True)
    await ensure_index(db.user_mfa, "user_id", unique=True)
    await ensure_index(db.login_attempts, "updated_at", expireAfterSeconds=86400)
    await ensure_index(db.password_resets, "token_hash")
    await ensure_index(db.password_resets, [("ip", 1), ("created_at", -1)])
    await ensure_index(db.password_resets, [("user_id", 1), ("created_at", -1)])
    await ensure_index(db.password_resets, "created_at")
    await ensure_index(db.users, "business_ids")
    # One payment reference can be recorded once per business, even if "Save" is pressed twice at the same moment.
    await ensure_index(db.billing_payments, [("business_id", 1), ("reference", 1)], unique=True,
                       partialFilterExpression={"reference": {"$type": "string"}}, name="one_reference_per_business")
    await ensure_index(db.clients, "id", unique=True)
    await ensure_index(db.clients, "email")
    await ensure_index(db.clients, "business_ids")
    await ensure_index(db.businesses, "id", unique=True)
    await ensure_index(db.businesses, "slug", unique=True)
    await ensure_unique_index(db.outlets, "id")
    await ensure_index(db.outlets, "business_id")
    await ensure_index(db.outlets, "qr_restaurant_id")
    await ensure_index(db.products, "id", unique=True)
    await ensure_index(db.products, "business_id")
    await ensure_index(db.products, "outlet_id")
    await ensure_index(db.products, [("source", 1), ("external_id", 1)])
    await ensure_index(db.qr_codes, "id", unique=True)
    await ensure_index(db.qr_codes, "business_id")
    await ensure_index(db.qr_codes, "outlet_id")
    await ensure_index(db.qr_codes, "qr_restaurant_id")
    await ensure_index(db.qr_codes, "token")
    await ensure_index(db.modules, "slug", unique=True)
    await ensure_index(db.business_modules, [("business_id", 1), ("module_slug", 1)], unique=True)
    await ensure_index(db.feature_flags, "business_id")
    await ensure_index(db.settings, [("business_id", 1), ("key", 1)])
    await ensure_index(db.audit_logs, [("business_id", 1), ("created_at", -1)])
    await ensure_index(db.audit_logs, [("created_at", -1)])
    # Queue claims and dashboards poll these every few seconds; without indexes each poll scans the collection.
    await ensure_index(db.pos_change_jobs, [("status", 1), ("run_after", 1)])
    await ensure_index(db.pos_change_jobs, [("status", 1), ("lease_until", 1)])
    await ensure_index(db.pos_change_jobs, [("business_id", 1), ("created_at", -1)])
    await ensure_index(db.pos_change_jobs, [("business_id", 1), ("resource", 1), ("status", 1)])
    await ensure_index(db.pos_privacy_erasures, "business_id")
    await ensure_index(db.integrations, "business_id")
    await ensure_index(db.plans, "slug", unique=True)
    await ensure_index(db.plans, "code")
    await ensure_index(db.plans, "sort_order")
    await ensure_index(db.subscriptions, "business_id", unique=True)
    # Each Razorpay event and payment is stored once, even if two deliveries race.
    await ensure_index(db.billing_events, "event_id", unique=True)
    await ensure_index(db.billing_payments, "payment_id", unique=True)
    await ensure_index(db.billing_payments, [("business_id", 1), ("created_at", -1)])
    await ensure_index(db.subscriptions, "plan_id")
    await ensure_index(db.features, "code", unique=True)
    await ensure_index(db.plan_entitlements, [("plan_id", 1), ("feature_code", 1)])
    await ensure_index(db.plan_limits, [("plan_id", 1), ("limit_code", 1)])
    await ensure_index(db.addon_catalog, "code", unique=True)
    await ensure_index(db.addon_entitlements, [("addon_id", 1), ("feature_code", 1)])
    await ensure_index(db.addon_limits, [("addon_id", 1), ("limit_code", 1)])
    await ensure_index(db.business_addons, [("business_id", 1), ("addon_id", 1)])
    await ensure_index(db.business_entitlement_overrides, [("business_id", 1), ("feature_code", 1)], unique=True)
    await ensure_index(db.business_limit_overrides, [("business_id", 1), ("limit_code", 1)], unique=True)
    await ensure_index(db.subscription_events, [("business_id", 1), ("created_at", -1)])
    await ensure_index(db.billing_events, [("business_id", 1), ("created_at", -1)])
    await ensure_index(db.pos_bridge_sync_runs, [("resource", 1), ("business_id", 1), ("created_at", -1)])
    await ensure_index(db.pos_bridge_sync_runs, "status")
    await ensure_index(db.pos_provisioning_jobs, "id", unique=True)
    await ensure_index(db.pos_profile_jobs, [("status", 1), ("run_after", 1)])
    await ensure_index(db.pos_product_jobs, [("status", 1), ("run_after", 1)])
    await ensure_index(db.pos_outlet_jobs, [("status", 1), ("run_after", 1)])
    await ensure_index(db.pos_reconcile_schedule, [("next_run", 1), ("lease_until", 1)])
    await ensure_index(db.pos_provisioning_jobs, [("status", 1), ("run_after", 1)])
    await ensure_index(db.pos_provisioning_jobs, [("business_id", 1), ("created_at", -1)])
    for config in POS_ADMIN_RESOURCES.values():
        collection = db[config["collection"]]
        await ensure_index(collection, "id", unique=True)
        await ensure_index(collection, "business_id")
        await ensure_index(collection, "outlet_id")
        await ensure_index(collection, "status")
        await ensure_index(collection, "created_at")
        await ensure_index(collection, "pos_external_id")
    for config in POS_BRIDGE_RESOURCES.values():
        collection = db[config["collection"]]
        await ensure_index(collection, "pos_external_id")
        await ensure_index(collection, "pos_synced")
    if INDEX_FAILURES:
        logger.error("Database index maintenance finished with %d problem(s); see the errors above", len(INDEX_FAILURES))
    else:
        logger.info("Database indexes created")

BACKGROUND_TASKS: set = set()
BACKGROUND_STOPPING: list = []  # non-empty once shutdown has begun


def start_background(coro, *, runs_forever: bool = True) -> asyncio.Task:
    """Start a long-running worker and keep a reference, so it is not garbage-collected and can be stopped cleanly."""
    task = asyncio.create_task(coro)
    name = getattr(coro, "__qualname__", "background worker")
    BACKGROUND_TASKS.add(task)

    def finished(done: asyncio.Task):
        BACKGROUND_TASKS.discard(done)
        if BACKGROUND_STOPPING or (not runs_forever and not done.cancelled() and not done.exception()):
            return
        # These workers are meant to run for as long as the server does. One that stops means sync, backups
        # or alerts have silently stopped, so it is reported (and reaches Sentry) instead of going unnoticed.
        reason = "was cancelled" if done.cancelled() else f"stopped: {done.exception()!r}" if done.exception() else "returned"
        logger.error("Background worker %s %s; restart the server to bring it back", name, reason)

    task.add_done_callback(finished)
    return task


@app.on_event("startup")
async def startup():
    if not PRODUCTION_CONFIG_STATUS.get("ok", True):
        raise RuntimeError("Invalid production configuration: " + "; ".join(PRODUCTION_CONFIG_STATUS["errors"]))
    await db.command("ping")
    await db.pos_profile_jobs.create_index([("status", 1), ("run_after", 1)])
    for problem in PRODUCTION_CONFIG_STATUS.get("errors", []):
        logger.error("Insecure production configuration: %s", problem)
    await seed_data()

    async def maintenance_task():
        try:
            await run_startup_maintenance()
        except Exception as exc:
            logger.exception("Startup maintenance failed after API boot: %s", exc)

    start_background(maintenance_task(), runs_forever=False)
    if POS_PROVISIONING_WORKER_ENABLED:
        start_background(pos_provisioning_worker())
    start_background(pos_sync_worker.run_forever())
    start_background(pos_privacy_worker.run_forever())
    if POS_CORE_API_BASE_URL:
        interval = int(os.environ.get("POS_RECONCILE_INTERVAL_SECONDS", "600"))
        start_background(PosReconciler(db, pos_sync_worker, tuple(POS_BRIDGE_RESOURCES), interval).run_forever())
    start_background(pos_entitlement_reconciliation_worker())
    start_background(backups.worker(db, logger))
    start_background(uptime_watch.worker(db, logger))
    start_background(housekeeping.worker(db, logger))
    start_background(pos_profile_updates.worker.run_forever())
    start_background(pos_product_commands.worker.run_forever())
    start_background(pos_product_commands.recover_forever())
    start_background(pos_outlet_commands.worker.run_forever())
    start_background(pos_outlet_commands.recover_forever())
    if subscription_lifecycle.expiry_mode() != "off":
        start_background(subscription_expiry_worker())
    logger.info("AdminCore API startup ready")

SUBSCRIPTION_EXPIRY_INTERVAL_SECONDS = max(60, int(os.environ.get("SUBSCRIPTION_EXPIRY_INTERVAL_SECONDS", "3600")))

async def run_subscription_expiry(now=None) -> dict:
    return await subscription_lifecycle.run_expiry(
        db, push_subscription_status_to_pos, record_subscription_event, create_audit_log, logger, now=now)

async def subscription_expiry_worker():
    while True:
        try:
            outcome = await run_subscription_expiry()
            if outcome["changed"] or outcome["failed"]:
                logger.info("Subscription lifecycle run: %s", outcome)
        except Exception as exc:  # keep the loop alive; the next run retries
            logger.exception("Subscription lifecycle run failed: %s", exc)
        await asyncio.sleep(SUBSCRIPTION_EXPIRY_INTERVAL_SECONDS)


# ===================================================================
# REQUEST HYGIENE
# ===================================================================
MAX_REQUEST_BYTES = int(os.environ.get("MAX_REQUEST_BYTES", str(2 * 1024 * 1024)))

CSRF_SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}

def csrf_rejected(request: Request) -> bool:
    """Browser sessions are cookies, so a cross-site page could otherwise submit requests with them. Unsafe
    cookie-authenticated requests must send X-Requested-With, which cross-origin pages cannot add without passing
    the CORS allowlist. Bearer-token and key-authenticated integrations are unaffected."""
    if request.method in CSRF_SAFE_METHODS:
        return False
    if not (request.cookies.get("access_token") or request.cookies.get("refresh_token")):
        return False
    if request.headers.get("authorization"):
        return False
    return request.headers.get("x-requested-with", "").lower() != "xmlhttprequest"

# Unauthenticated routes where every request costs a password hash, an email or a database write.
AUTH_LIMITED_PATHS = {"/api/auth/login", "/api/auth/register", "/api/auth/forgot-password", "/api/auth/reset-password", "/api/auth/mfa/verify"}
# Per visitor (as the website reports them), and a much higher ceiling per network address that cannot be
# forged, which catches requests sent straight to the server address with a made-up visitor address.
AUTH_SOURCE_LIMITER = SlidingWindowLimiter(int(os.environ.get("AUTH_REQUESTS_PER_MINUTE_PER_SOURCE", "30")))
AUTH_NETWORK_LIMITER = SlidingWindowLimiter(int(os.environ.get("AUTH_REQUESTS_PER_MINUTE_PER_NETWORK", "240")))
ADDRESS_HEADER_NAMES = {"x-forwarded-for", "cf-connecting-ip", "true-client-ip", "x-real-ip", "forwarded", "cf-ray", "x-vercel-forwarded-for", "rndr-id"}
PROXY_HEADERS_LOGGED: list = []

@app.middleware("http")
async def request_hygiene(request: Request, call_next):
    request_id = request.headers.get("x-request-id") or uuid.uuid4().hex
    request_id = re.sub(r"[^A-Za-z0-9._-]", "", request_id)[:64] or uuid.uuid4().hex
    if csrf_rejected(request):
        return Response(status_code=403, content='{"detail":"Missing CSRF header"}', media_type="application/json", headers={"X-Request-ID": request_id})
    if request.method == "POST" and request.url.path in AUTH_LIMITED_PATHS:
        if not PROXY_HEADERS_LOGGED and PRODUCTION_CONFIG_STATUS.get("production"):
            # Once per start: which address headers the hosting sends (names only), so the limit below can be checked.
            PROXY_HEADERS_LOGGED.append(True)
            logger.info("Address headers on sign-in requests: %s; forwarded entries: %s",
                        sorted(name for name in request.headers.keys() if name.lower() in ADDRESS_HEADER_NAMES),
                        len([part for part in request.headers.get("x-forwarded-for", "").split(",") if part.strip()]))
        wait = AUTH_SOURCE_LIMITER.retry_after(client_ip_for(request)) or AUTH_NETWORK_LIMITER.retry_after(network_key_for(request))
        if wait:
            return Response(status_code=429, content='{"detail":"Too many attempts. Wait a minute and try again."}',
                            media_type="application/json", headers={"X-Request-ID": request_id, "Retry-After": str(wait)})
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > MAX_REQUEST_BYTES:
        return Response(status_code=413, content='{"detail":"Request body too large"}', media_type="application/json", headers={"X-Request-ID": request_id})
    try:
        response = await call_next(request)
    except RequestBodyTooLarge:
        raise  # answered with 413 by BodySizeLimitMiddleware
    except Exception:
        # Keep a correlation id on the log line so a customer-reported failure can be found.
        logger.exception("Unhandled error request_id=%s method=%s path=%s", request_id, request.method, request.url.path)
        return Response(status_code=500, content='{"detail":"Internal server error"}', media_type="application/json", headers={"X-Request-ID": request_id})
    response.headers["X-Request-ID"] = request_id
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault("Cache-Control", "no-store")
    if PRODUCTION_CONFIG_STATUS.get("production"):
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    return response


class RequestBodyTooLarge(Exception):
    pass


class BodySizeLimitMiddleware:
    """Counts body bytes as they arrive. The Content-Length check above cannot see chunked uploads, which
    declare no length, so without this a single request could stream an unbounded body into memory."""

    def __init__(self, app, max_bytes: int):
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        received = 0
        started = False
        exceeded = False

        async def limited_receive():
            nonlocal received, exceeded
            message = await receive()
            if exceeded:
                # Later reads (a response watching for client disconnect) pass through with the rest of the
                # upload discarded, so the refusal can still be delivered and nothing accumulates in memory.
                return {**message, "body": b""} if message["type"] == "http.request" else message
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_bytes:
                    exceeded = True
                    raise RequestBodyTooLarge()
            return message

        async def tracking_send(message):
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, limited_receive, tracking_send)
        except RequestBodyTooLarge:
            if started:
                return  # a refusal is already on its way to the client
            await send({"type": "http.response.start", "status": 413,
                        "headers": [(b"content-type", b"application/json")]})
            await send({"type": "http.response.body", "body": b'{"detail":"Request body too large"}'})


app.add_middleware(BodySizeLimitMiddleware, max_bytes=MAX_REQUEST_BYTES)


# ===================================================================
# CORS MIDDLEWARE
# ===================================================================
frontend_url = os.environ.get("FRONTEND_URL", "http://localhost:3000")
extra_cors_origins = [
    origin.strip()
    for origin in os.environ.get("CORS_ORIGINS", "").split(",")
    if origin.strip() and origin.strip() != "*"
]
# Local development origins are trusted only outside production; a credentialed CORS allowlist that
# always includes localhost lets any page served on a staff member's machine call the live API.
LOCAL_DEV_ORIGINS = [
    "http://localhost:3000",
    "http://localhost:3001",
    "http://127.0.0.1:3000",
    "http://127.0.0.1:3001",
]
def cors_allowed_origins(production: bool, frontend: str, extra: list) -> list:
    return list(dict.fromkeys([frontend, *([] if production else LOCAL_DEV_ORIGINS), *extra]))

allowed_origins = cors_allowed_origins(bool(PRODUCTION_CONFIG_STATUS.get("production")), frontend_url, extra_cors_origins)
app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    # No wildcard default: a credentialed *.vercel.app match would trust every Vercel deployment.
    allow_origin_regex=os.environ.get("CORS_ORIGIN_REGEX") or None,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Total-Count", "X-POS-Refresh-Status", "X-Request-ID", "Retry-After"],
)


# ===================================================================
# SHUTDOWN
# ===================================================================
@app.on_event("shutdown")
async def shutdown_db_client():
    # Stop the background workers before closing the database; otherwise each update logs
    # "Cannot use MongoClient after close" errors from workers still running on the old copy.
    BACKGROUND_STOPPING.append(True)
    for task in BACKGROUND_TASKS:
        task.cancel()
    if BACKGROUND_TASKS:
        await asyncio.wait(list(BACKGROUND_TASKS), timeout=10)
    client.close()


"""Which features and limits a business has: plan + add-ons + overrides."""

from bson import ObjectId
from datetime import datetime, timezone
from fastapi import HTTPException
from platform_rbac import is_platform_staff
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError
from typing import Optional
from core.catalog import FEATURE_TO_MODULE, MODULE_BASE_FEATURE, POS_RESOURCE_MODULES
from core.database import db


async def seed_business_defaults(business_id: str):
    existing_modules = await db.business_modules.count_documents({"business_id": business_id})
    if existing_modules == 0:
        modules = await db.modules.find({}, {"_id": 0}).to_list(100)
        for mod in modules:
            await ensure_business_module_row(business_id, mod["slug"])

    existing_settings = await db.settings.count_documents({"business_id": business_id})
    if existing_settings == 0:
        for s in [
            # Taskoora's market and plan pricing are Indian; new businesses start on IST and rupees.
            {"category": "general", "key": "timezone", "value": "Asia/Kolkata", "type": "select", "label": "Timezone", "description": "Business timezone"},
            {"category": "general", "key": "currency", "value": "INR", "type": "select", "label": "Currency", "description": "Default currency"},
            {"category": "general", "key": "language", "value": "en", "type": "select", "label": "Language", "description": "Default language"},
            {"category": "notifications", "key": "email_notifications", "value": "true", "type": "boolean", "label": "Email Notifications", "description": "Send email notifications"},
            {"category": "notifications", "key": "sms_notifications", "value": "false", "type": "boolean", "label": "SMS Notifications", "description": "Send SMS notifications"},
        ]:
            s["id"] = str(ObjectId())
            s["business_id"] = business_id
            s["created_at"] = datetime.now(timezone.utc).isoformat()
            await db.settings.insert_one(s)

async def ensure_business_module_row(business_id: str, module_slug: str) -> dict:
    row = await db.business_modules.find_one({"business_id": business_id, "module_slug": module_slug}, {"_id": 0})
    if row:
        return row
    module = await db.modules.find_one({"slug": module_slug}, {"_id": 0})
    if not module:
        raise HTTPException(status_code=404, detail=f"Module not found: {module_slug}")
    row = {
        "id": str(ObjectId()),
        "business_id": business_id,
        "module_slug": module_slug,
        "enabled": module.get("is_core", False),
        "config": module.get("default_config", {}),
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    try:
        return await db.business_modules.find_one_and_update({"business_id": business_id, "module_slug": module_slug}, {"$setOnInsert": row},
            upsert=True, return_document=ReturnDocument.AFTER, projection={"_id": 0})
    except DuplicateKeyError:
        # A simultaneous first request may have initialized the same module.
        pass
    existing = await db.business_modules.find_one({"business_id": business_id, "module_slug": module_slug}, {"_id": 0})
    if not existing:
        raise HTTPException(409, "Module settings changed during initialization; retry the request")
    return existing

def effective_module_enabled(row: Optional[dict], module: Optional[dict], allowed_modules) -> bool:
    """A switch a person changed on purpose wins. Otherwise a module follows the plan: core modules are
    always on, others are on when the plan includes them. (Rows used to start "off" for every non-core
    module, so paying restaurants had features blocked here that the POS gave them.)"""
    if row and row.get("explicit_toggle"):
        return bool(row.get("enabled"))
    return bool((module or {}).get("is_core")) or (module or {}).get("slug") in set(allowed_modules or [])


async def require_business_module_enabled(business_id: Optional[str], module_slug: Optional[str]):
    if not business_id or not module_slug:
        return
    operational_modules = (set(POS_RESOURCE_MODULES.values()) - {"users_roles", "integrations", "audit_security"}) | {"businesses", "products", "qr_codes", "outlets", "reports"}
    if module_slug in operational_modules:
        business = await db.businesses.find_one({"id": business_id}, {"_id": 0})
        if business and business.get("pos_provisioning_status") in {"pending", "failed", "not_configured"}:
            raise HTTPException(status_code=409, detail={
                "code": "POS_BUSINESS_NOT_READY", "business_id": business_id,
                "provisioning_status": business["pos_provisioning_status"],
                "message": "Business setup is incomplete. Check provisioning status and retry before using POS operations.",
            })
    base_feature = MODULE_BASE_FEATURE.get(module_slug)
    if base_feature:
        await require_feature(business_id, base_feature)
    row = await ensure_business_module_row(business_id, module_slug)
    enabled = bool(row.get("enabled", False))
    module = None
    if not row.get("explicit_toggle"):
        module = await db.modules.find_one({"slug": module_slug}, {"_id": 0, "name": 1, "slug": 1, "is_core": 1})
        enabled = effective_module_enabled(row, module, (await get_business_entitlements(business_id)).get("modules_allowed", []))
    if not enabled:
        module = module or await db.modules.find_one({"slug": module_slug}, {"_id": 0, "name": 1})
        label = module.get("name") if module else module_slug
        raise_entitlement_error("MODULE_DISABLED", module=module_slug, detail=f"{label} module is disabled for this business")

async def require_module_for_business_scope(user: dict, business_id: Optional[str], module_slug: Optional[str]):
    if not module_slug:
        return
    if business_id:
        await require_business_module_enabled(business_id, module_slug)
        return
    if is_platform_staff(user):
        return
    for allowed_business_id in user.get("business_ids", []):
        await require_business_module_enabled(allowed_business_id, module_slug)

def raise_entitlement_error(code: str, **payload):
    detail = {"code": code, "upgradeRequired": code in ["FEATURE_NOT_INCLUDED", "PLAN_LIMIT_REACHED"], **payload}
    raise HTTPException(status_code=403, detail=detail)

def limit_value_add(base, add):
    if base == "unlimited" or add == "unlimited":
        return "unlimited"
    if base is None:
        return add
    if add is None:
        return base
    return int(base) + int(add)

def limit_allows(value, current: int) -> bool:
    if value == "unlimited":
        return True
    if value is None:
        return False
    return current < int(value)

async def get_business_plan(business_id: str) -> tuple[Optional[dict], Optional[dict]]:
    sub = await db.subscriptions.find_one({"business_id": business_id}, {"_id": 0})
    plan = None
    if sub:
        plan = await db.plans.find_one({"id": sub.get("plan_id")}, {"_id": 0})
        if not plan and sub.get("plan_slug"):
            plan_slug = str(sub.get("plan_slug")).lower()
            plan = await db.plans.find_one({"$or": [{"slug": plan_slug}, {"code": plan_slug.upper()}]}, {"_id": 0})
        if plan and sub.get("plan_id") != plan.get("id"):
            await db.subscriptions.update_one(
                {"id": sub.get("id")},
                {"$set": {"plan_id": plan["id"], "plan_slug": plan["slug"], "updated_at": datetime.now(timezone.utc).isoformat()}},
            )
            sub = {**sub, "plan_id": plan["id"], "plan_slug": plan["slug"]}
    if not plan:
        business = await db.businesses.find_one({"id": business_id}, {"_id": 0, "plan": 1})
        plan_slug = str((business or {}).get("plan") or "free").lower()
        if plan_slug == "enterprise":
            plan_slug = "business"
        plan = await db.plans.find_one({"$or": [{"slug": plan_slug}, {"code": plan_slug.upper()}]}, {"_id": 0})
        if plan and not sub:
            sub = {
                "id": "",
                "business_id": business_id,
                "plan_id": plan["id"],
                "plan_slug": plan["slug"],
                "status": "active",
                "billing_cycle": "monthly",
            }
    return sub, plan

async def get_business_entitlements(business_id: str) -> dict:
    sub, plan = await get_business_plan(business_id)
    features = {}
    limits = {}
    modules_allowed = set()
    sources = {"plan": [], "addons": [], "overrides": []}
    # "pending_payment": the POS is closed until the first payment, but the restaurant must still be set up
    # (staff, outlets, menu) in the admin panel, so its plan's features count here.
    subscription_active = bool(sub and sub.get("status") in ["trial", "trialing", "active", "renewal", "past_due", "pending_payment"])

    if plan and subscription_active:
        plan_rows = await db.plan_entitlements.find({"plan_id": plan["id"], "enabled": True}, {"_id": 0}).to_list(500)
        if not plan_rows and plan.get("features"):
            plan_rows = [{"feature_code": key, "enabled": bool(value)} for key, value in plan.get("features", {}).items() if value]
        for row in plan_rows:
            code = row.get("feature_code")
            if code:
                features[code] = True
                module_slug = FEATURE_TO_MODULE.get(code)
                if module_slug:
                    modules_allowed.add(module_slug)
                sources["plan"].append(code)
        for module_slug in plan.get("included_modules", []):
            modules_allowed.add(module_slug)
            base_feature = MODULE_BASE_FEATURE.get(module_slug)
            if base_feature:
                features[base_feature] = True
        limit_rows = await db.plan_limits.find({"plan_id": plan["id"]}, {"_id": 0}).to_list(200)
        if limit_rows:
            limits = {row["limit_code"]: row.get("value") for row in limit_rows}
        else:
            limits = {str(k).replace("max_", "") + ".max": v for k, v in plan.get("limits", {}).items() if str(k).startswith("max_")}

    addon_rows = await db.business_addons.find({"business_id": business_id, "status": "active"}, {"_id": 0}).to_list(100)
    for purchased in addon_rows:
        addon_id = purchased.get("addon_id")
        ent_rows = await db.addon_entitlements.find({"addon_id": addon_id, "enabled": True}, {"_id": 0}).to_list(200)
        for row in ent_rows:
            code = row.get("feature_code")
            if code:
                features[code] = True
                module_slug = FEATURE_TO_MODULE.get(code)
                if module_slug:
                    modules_allowed.add(module_slug)
                sources["addons"].append(code)
        limit_rows = await db.addon_limits.find({"addon_id": addon_id}, {"_id": 0}).to_list(100)
        quantity = int(purchased.get("quantity") or 1)
        for row in limit_rows:
            code = row.get("limit_code")
            value = row.get("value")
            if isinstance(value, int):
                value = value * quantity
            limits[code] = limit_value_add(limits.get(code), value)

    override_rows = await db.business_entitlement_overrides.find({"business_id": business_id}, {"_id": 0}).to_list(200)
    for row in override_rows:
        code = row.get("feature_code")
        if not code:
            continue
        features[code] = bool(row.get("enabled", True))
        module_slug = FEATURE_TO_MODULE.get(code)
        if module_slug and row.get("enabled", True):
            modules_allowed.add(module_slug)
        sources["overrides"].append(code)
    limit_override_rows = await db.business_limit_overrides.find({"business_id": business_id}, {"_id": 0}).to_list(100)
    for row in limit_override_rows:
        limits[row["limit_code"]] = row.get("value")

    module_rows = await db.business_modules.find({"business_id": business_id}, {"_id": 0}).to_list(200)
    module_enabled = {row["module_slug"]: bool(row.get("enabled", False)) for row in module_rows}
    effective_modules = sorted([module for module in modules_allowed if module_enabled.get(module, False)])
    billing_policy = await db.businesses.find_one({"id": business_id}, {"fulfillment_modes": 1}) or {}
    return {
        "fulfillment_modes": billing_policy.get("fulfillment_modes"),
        "business_id": business_id,
        "subscription": sub,
        "plan": plan,
        "subscription_active": subscription_active,
        "features": features,
        "limits": limits,
        "modules_allowed": sorted(modules_allowed),
        "modules_enabled": sorted([key for key, value in module_enabled.items() if value]),
        "effective_modules": effective_modules,
        "module_overrides": {row["module_slug"]: bool(row.get("enabled"))
                             for row in module_rows if row.get("explicit_toggle")},
        "sources": sources,
    }

async def has_feature(business_id: str, feature_code: str) -> bool:
    entitlements = await get_business_entitlements(business_id)
    return bool(entitlements["features"].get(feature_code))

async def require_feature(business_id: Optional[str], feature_code: Optional[str]):
    if not business_id or not feature_code:
        return
    entitlements = await get_business_entitlements(business_id)
    if not entitlements["features"].get(feature_code):
        sub, plan = entitlements.get("subscription"), entitlements.get("plan")
        if sub and not entitlements.get("subscription_active"):
            # The plan may well include this; it is the subscription that has ended. Saying "bigger plan" would mislead.
            raise_entitlement_error("SUBSCRIPTION_INACTIVE", feature=feature_code, subscriptionStatus=sub.get("status"))
        raise_entitlement_error("FEATURE_NOT_INCLUDED", feature=feature_code, currentPlan=(plan or {}).get("name") or (plan or {}).get("slug"))

async def get_limit(business_id: str, limit_code: str):
    entitlements = await get_business_entitlements(business_id)
    return entitlements["limits"].get(limit_code)

async def enforce_business_count_limit(user: dict):
    """A customer owner may run as many businesses as the most generous plan among their existing businesses allows.
    The first business is always allowed; Taskoora staff are not limited."""
    if is_platform_staff(user):
        return
    owned = [bid for bid in dict.fromkeys(user.get("business_ids", [])) if bid]
    if not owned:
        return
    allowances = [await get_limit(bid, "businesses.max") for bid in owned]
    if "unlimited" in allowances:
        return
    numeric = [int(value) for value in allowances if isinstance(value, (int, float)) or (isinstance(value, str) and value.isdigit())]
    allowed = max(numeric) if numeric else 1
    if len(owned) >= allowed:
        raise_entitlement_error("PLAN_LIMIT_REACHED", limit="businesses.max", allowed=allowed, current=len(owned))

async def enforce_limit(business_id: str, limit_code: str, current_usage: int):
    allowed = await get_limit(business_id, limit_code)
    if not limit_allows(allowed, current_usage):
        raise_entitlement_error("PLAN_LIMIT_REACHED", limit=limit_code, allowed=allowed, current=current_usage)

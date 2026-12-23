"""Business control overview. Mounted at /api/control-center."""

from fastapi import APIRouter, HTTPException, Query, Request
from platform_rbac import is_platform_staff
from typing import Optional
from core.database import db
from core.pos_read_scope import POS_ADMIN_RESOURCES, pos_business_filter, pos_read_filter
from core.security import get_current_user, require_business_admin_scope, require_platform_permission

control_center_router = APIRouter(prefix="/control-center", tags=["control-center"])

SAAS_CONTROL_MODULES = [
    {"key": "businesses", "label": "Businesses", "path": "/businesses", "collection": "businesses"},
    {"key": "users", "label": "Users", "path": "/users", "collection": "users"},
    {"key": "roles", "label": "Roles", "path": "/users", "collection": "users"},
    {"key": "modules", "label": "Modules", "path": "/modules", "collection": "modules"},
    {"key": "plans", "label": "Plans", "path": "/plans", "collection": "plans"},
    {"key": "subscriptions", "label": "Subscriptions", "path": "/subscriptions", "collection": "subscriptions"},
    {"key": "billing", "label": "Billing", "path": "/subscriptions", "collection": "subscriptions"},
    {"key": "feature-flags", "label": "Feature Flags", "path": "/feature-flags", "collection": "feature_flags"},
    {"key": "audit-logs", "label": "Audit Logs", "path": "/audit-logs", "collection": "audit_logs"},
    {"key": "integrations", "label": "Integrations", "path": "/integrations", "collection": "integrations"},
]

async def count_for_business(collection_name: str, business_id: Optional[str]) -> int:
    if collection_name == "businesses":
        return await db.businesses.count_documents({"id": business_id} if business_id else {})
    if collection_name == "users":
        return await db.users.count_documents({"business_ids": business_id} if business_id else {})
    if collection_name == "modules":
        return await db.business_modules.count_documents({"business_id": business_id, "enabled": True}) if business_id else await db.modules.count_documents({})
    query = {"business_id": business_id} if business_id else {}
    if collection_name.startswith("pos_"):
        query["source_present"] = {"$ne": False}
    return await db[collection_name].count_documents(query)


def monthly_recurring_revenue(subscriptions, plan_by_id) -> float:
    """Only paying customers count; free trials are not income yet. Yearly plans count as a twelfth per month."""
    mrr = 0
    for sub in subscriptions:
        if sub.get("status") != "active":
            continue
        pricing = plan_by_id.get(sub.get("plan_id"), {}).get("pricing", {})
        monthly, yearly = pricing.get("monthly", 0) or 0, pricing.get("yearly", 0) or 0
        mrr += (yearly / 12) if sub.get("billing_cycle") == "yearly" and yearly else monthly
    return mrr

@control_center_router.get("/overview")
async def get_control_center_overview(request: Request, business_id: Optional[str] = Query(None)):
    user = await get_current_user(request)
    if is_platform_staff(user):
        require_platform_permission(user, "businesses.read")
    elif business_id:
        await require_business_admin_scope(user, business_id, permission="businesses.read")
    else:
        authorized = []
        for target in user.get("business_ids", []):
            try:
                await require_business_admin_scope(user, target, permission="businesses.read")
                authorized.append(target)
            except HTTPException as exc:
                if exc.status_code not in {403, 404}:
                    raise
        user = {**user, "business_ids": authorized}
    base_filter = await pos_business_filter(user, business_id)
    scoped_business_id = base_filter.get("business_id") if isinstance(base_filter.get("business_id"), str) else business_id
    scoped_business_ids = [scoped_business_id] if scoped_business_id else []
    if not scoped_business_id and not is_platform_staff(user):
        scoped_business_ids = user.get("business_ids", [])

    async def count_for_control_scope(collection_name: str) -> int:
        if scoped_business_id or is_platform_staff(user):
            return await count_for_business(collection_name, scoped_business_id)
        if collection_name == "businesses":
            return await db.businesses.count_documents({"id": {"$in": scoped_business_ids}})
        if collection_name == "users":
            return await db.users.count_documents({"business_ids": {"$in": scoped_business_ids}})
        if collection_name == "modules":
            return await db.business_modules.count_documents({"business_id": {"$in": scoped_business_ids}, "enabled": True})
        query = {"business_id": {"$in": scoped_business_ids}}
        if collection_name.startswith("pos_"):
            query["source_present"] = {"$ne": False}
        return await db[collection_name].count_documents(query)

    active_sub_query = {"status": {"$in": ["active", "trial"]}}
    if scoped_business_id:
        active_sub_query["business_id"] = scoped_business_id
    elif not is_platform_staff(user):
        active_sub_query["business_id"] = {"$in": scoped_business_ids}
    active_subscriptions = await db.subscriptions.find(active_sub_query, {"_id": 0}).to_list(500)
    plan_ids = list({sub.get("plan_id") for sub in active_subscriptions if sub.get("plan_id")})
    plans = await db.plans.find({"id": {"$in": plan_ids}}, {"_id": 0, "id": 1, "pricing": 1}).to_list(100) if plan_ids else []
    plan_by_id = {plan["id"]: plan for plan in plans}
    mrr = monthly_recurring_revenue(active_subscriptions, plan_by_id)

    saas_modules = []
    for module in SAAS_CONTROL_MODULES:
        if module["key"] == "roles":
            if scoped_business_id:
                role_query = {"business_ids": scoped_business_id}
            elif not is_platform_staff(user):
                role_query = {"business_ids": {"$in": scoped_business_ids}}
            else:
                role_query = {}
            roles = await db.users.distinct("role", role_query)
            count = len([role for role in roles if role])
        elif module["key"] == "billing":
            count = len(active_subscriptions)
        else:
            count = await count_for_control_scope(module["collection"])
        saas_modules.append({**module, "count": count})

    pos_modules = []
    pos_total_records = 0
    for key, config in POS_ADMIN_RESOURCES.items():
        try:
            query = await pos_read_filter(user, business_id, key)
        except HTTPException as exc:
            if exc.status_code != 403:
                raise
            continue
        count = await db[config["collection"]].count_documents(query)
        pos_total_records += count
        pos_modules.append({
            "key": key,
            "label": config["label"],
            "path": f"/pos-admin/{key}",
            "count": count,
            "statuses": config["statuses"],
        })

    if scoped_business_id:
        business_query = {"id": scoped_business_id}
        audit_query = {"business_id": scoped_business_id}
    elif not is_platform_staff(user):
        business_query = {"id": {"$in": scoped_business_ids}}
        audit_query = {"business_id": {"$in": scoped_business_ids}}
    else:
        business_query = {}
        audit_query = {}
    recent_activity = await db.audit_logs.find(audit_query, {"_id": 0}).sort("created_at", -1).limit(12).to_list(12)

    return {
        "scope": "business" if scoped_business_id else "platform",
        "business_id": scoped_business_id or "",
        "summary": {
            "businesses": await db.businesses.count_documents(business_query),
            "users": await count_for_control_scope("users"),
            "active_subscriptions": len(active_subscriptions),
            "monthly_recurring_revenue": round(mrr, 2),
            "saas_modules": len(SAAS_CONTROL_MODULES),
            "pos_modules": len(pos_modules),
            "pos_records": pos_total_records,
        },
        "saas_modules": saas_modules,
        "pos_modules": pos_modules,
        "recent_activity": recent_activity,
    }

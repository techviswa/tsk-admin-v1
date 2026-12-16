"""Plans and prices. Mounted at /api/plans."""

from bson import ObjectId
from datetime import datetime, timezone
from fastapi import APIRouter, HTTPException, Request
from pos_entitlements import PLANS as POS_PLAN_MAPPING
from core.audit import create_audit_log
from core.database import db
from core.models import PlanCreate, PlanUpdate
from core.security import get_current_user, require_platform_permission

plan_router = APIRouter(prefix="/plans", tags=["plans"])

@plan_router.get("")
async def list_plans(request: Request):
    await get_current_user(request)
    plans = await db.plans.find({}, {"_id": 0}).sort("sort_order", 1).to_list(20)
    # The POS enforces plans by its own keys; show staff which one each AdminCore plan becomes.
    return [{**plan, "pos_plan": POS_PLAN_MAPPING.get(str(plan.get("slug") or "").lower())} for plan in plans]

@plan_router.post("")
async def create_plan(data: PlanCreate, request: Request):
    user = await get_current_user(request)
    require_platform_permission(user, "plans.write")
    if await db.plans.find_one({"slug": data.slug}):
        raise HTTPException(status_code=400, detail="Another plan already uses this short code")
    doc = {"id": str(ObjectId()), "name": data.name, "slug": data.slug, "description": data.description, "is_active": True, "is_default": False, "trial_days": data.trial_days, "pricing": data.pricing, "limits": data.limits, "included_modules": data.included_modules, "features": data.features, "sort_order": data.sort_order, "created_at": datetime.now(timezone.utc).isoformat(), "updated_at": datetime.now(timezone.utc).isoformat()}
    await db.plans.insert_one(doc)
    await create_audit_log(None, user["id"], user["email"], "created", "plan", doc["id"], {"name": data.name})
    return {k: v for k, v in doc.items() if k != "_id"}

@plan_router.get("/{plan_id}")
async def get_plan(plan_id: str, request: Request):
    await get_current_user(request)
    plan = await db.plans.find_one({"id": plan_id}, {"_id": 0})
    if not plan:
        raise HTTPException(status_code=404, detail="Plan not found")
    return plan

@plan_router.put("/{plan_id}")
async def update_plan(plan_id: str, data: PlanUpdate, request: Request):
    user = await get_current_user(request)
    require_platform_permission(user, "plans.write")
    before = await db.plans.find_one({"id": plan_id}, {"_id": 0})
    if not before:
        raise HTTPException(status_code=404, detail="Plan not found")
    update_data = {k: v for k, v in data.model_dump().items() if v is not None}
    update_data["updated_at"] = datetime.now(timezone.utc).isoformat()
    result = await db.plans.update_one({"id": plan_id}, {"$set": update_data})
    if result.matched_count == 0:
        raise HTTPException(status_code=404, detail="Plan not found")
    await create_audit_log(None, user["id"], user["email"], "updated", "plan", plan_id, {**update_data, "before": {k: before.get(k) for k in update_data if k != "updated_at"}})
    return await db.plans.find_one({"id": plan_id}, {"_id": 0})

@plan_router.delete("/{plan_id}")
async def delete_plan(plan_id: str, request: Request):
    user = await get_current_user(request)
    require_platform_permission(user, "plans.delete")
    active_subs = await db.subscriptions.count_documents({"plan_id": plan_id, "status": {"$in": ["active", "trial"]}})
    if active_subs > 0:
        raise HTTPException(status_code=400, detail=f"Cannot delete plan with {active_subs} active subscriptions")
    result = await db.plans.delete_one({"id": plan_id})
    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Plan not found")
    await create_audit_log(None, user["id"], user["email"], "deleted", "plan", plan_id)
    return {"message": "Plan deleted"}

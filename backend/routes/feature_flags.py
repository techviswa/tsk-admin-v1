"""Feature flags. Mounted at /api/feature-flags."""

from bson import ObjectId
from datetime import datetime, timezone
from fastapi import APIRouter, HTTPException, Request
from platform_rbac import is_platform_staff
from core.audit import create_audit_log
from core.catalog import CORE_FEATURE_MODULES
from core.database import db
from core.entitlements import require_business_module_enabled
from core.models import FeatureFlagCreate, FeatureFlagUpdate
from core.security import get_current_user, require_business_admin_scope, require_record_owner_candidate

ff_router = APIRouter(prefix="/feature-flags", tags=["feature-flags"])

@ff_router.get("/business/{business_id}")
async def list_feature_flags(business_id: str, request: Request):
    user = await get_current_user(request)
    await require_business_admin_scope(user, business_id, permission="businesses.read")
    if not is_platform_staff(user):
        await require_business_module_enabled(business_id, CORE_FEATURE_MODULES["feature_flags"])
    return await db.feature_flags.find({"business_id": business_id}, {"_id": 0}).to_list(100)

@ff_router.post("/business/{business_id}")
async def create_feature_flag(business_id: str, data: FeatureFlagCreate, request: Request):
    user = await get_current_user(request)
    await require_business_admin_scope(user, business_id, permission="modules.write", owner_only=True)
    if not is_platform_staff(user):
        await require_business_module_enabled(business_id, CORE_FEATURE_MODULES["feature_flags"])
    doc = {"id": str(ObjectId()), "business_id": business_id, "key": data.key, "name": data.name, "description": data.description, "enabled": data.enabled, "conditions": {}, "created_at": datetime.now(timezone.utc).isoformat(), "updated_at": datetime.now(timezone.utc).isoformat()}
    await db.feature_flags.insert_one(doc)
    await create_audit_log(business_id, user["id"], user["email"], "created", "feature_flag", doc["id"], {"key": data.key})
    return {k: v for k, v in doc.items() if k != "_id"}

@ff_router.put("/{flag_id}")
async def update_feature_flag(flag_id: str, data: FeatureFlagUpdate, request: Request):
    user = await get_current_user(request)
    require_record_owner_candidate(user, "modules.write")
    existing = await db.feature_flags.find_one({"id": flag_id}, {"_id": 0, "business_id": 1})
    if not existing:
        raise HTTPException(status_code=404, detail="Feature flag not found")
    await require_business_admin_scope(user, existing.get("business_id"), permission="modules.write", owner_only=True)
    if not is_platform_staff(user):
        await require_business_module_enabled(existing.get("business_id"), CORE_FEATURE_MODULES["feature_flags"])
    update_data = {k: v for k, v in data.model_dump().items() if v is not None}
    update_data["updated_at"] = datetime.now(timezone.utc).isoformat()
    result = await db.feature_flags.update_one({"id": flag_id}, {"$set": update_data})
    if result.matched_count == 0:
        raise HTTPException(status_code=404, detail="Feature flag not found")
    flag = await db.feature_flags.find_one({"id": flag_id}, {"_id": 0})
    await create_audit_log(flag["business_id"], user["id"], user["email"], "updated", "feature_flag", flag_id, update_data)
    return flag

@ff_router.delete("/{flag_id}")
async def delete_feature_flag(flag_id: str, request: Request):
    user = await get_current_user(request)
    require_record_owner_candidate(user, "modules.write")
    flag = await db.feature_flags.find_one({"id": flag_id})
    if not flag:
        raise HTTPException(status_code=404, detail="Feature flag not found")
    await require_business_admin_scope(user, flag.get("business_id"), permission="modules.write", owner_only=True)
    if not is_platform_staff(user):
        await require_business_module_enabled(flag.get("business_id"), CORE_FEATURE_MODULES["feature_flags"])
    await db.feature_flags.delete_one({"id": flag_id})
    await create_audit_log(flag["business_id"], user["id"], user["email"], "deleted", "feature_flag", flag_id)
    return {"message": "Feature flag deleted"}

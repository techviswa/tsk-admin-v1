"""Turning modules on and off per business. Mounted at /api/modules."""

from bson import ObjectId
from datetime import datetime, timezone
from fastapi import APIRouter, HTTPException, Request
from platform_rbac import has_platform_permission
from core.audit import create_audit_log
from core.catalog import MODULE_BASE_FEATURE
from core.database import db
from core.entitlements import effective_module_enabled, enforce_limit, ensure_business_module_row, get_business_entitlements, get_business_plan, has_feature, raise_entitlement_error
from core.models import ModuleToggle
from core.security import get_current_user, require_business_management, validate_business_access

module_router = APIRouter(prefix="/modules", tags=["modules"])

@module_router.get("")
async def list_modules(request: Request):
    await get_current_user(request)
    return await db.modules.find({}, {"_id": 0}).sort([("sort_order", 1), ("category", 1), ("name", 1)]).to_list(200)

@module_router.get("/business/{business_id}")
async def list_business_modules(business_id: str, request: Request):
    user = await get_current_user(request)
    await validate_business_access(user, business_id)
    entitlements = await get_business_entitlements(business_id)
    allowed_modules = set(entitlements.get("modules_allowed", []))
    override_features = set(entitlements.get("sources", {}).get("overrides", []))
    biz_modules = await db.business_modules.find({"business_id": business_id}, {"_id": 0}).to_list(100)
    all_modules = await db.modules.find({}, {"_id": 0}).sort([("sort_order", 1), ("category", 1), ("name", 1)]).to_list(200)
    biz_module_map = {bm["module_slug"]: bm for bm in biz_modules}
    result = []
    for mod in all_modules:
        bm = biz_module_map.get(mod["slug"])
        if not bm:
            bm = await ensure_business_module_row(business_id, mod["slug"])
        base_feature = MODULE_BASE_FEATURE.get(mod["slug"])
        result.append({
            **mod,
            "enabled": effective_module_enabled(bm, mod, allowed_modules),
            "follows_plan": not bm.get("explicit_toggle"),
            "config": bm.get("config", {}),
            "business_id": business_id,
            "included": mod["slug"] in allowed_modules,
            "outside_plan": mod["slug"] not in allowed_modules,
            "override": bool(base_feature and base_feature in override_features),
            "base_feature": base_feature,
        })
    return result

@module_router.put("/business/{business_id}/{module_slug}")
async def toggle_business_module(business_id: str, module_slug: str, data: ModuleToggle, request: Request):
    user = await get_current_user(request)
    if user["role"] != "business_owner" and not has_platform_permission(user, "modules.write"):
        raise HTTPException(status_code=403, detail="Insufficient permissions")
    await require_business_management(user, business_id, owner_only=True)
    base_feature = MODULE_BASE_FEATURE.get(module_slug)
    if data.enabled and base_feature and not await has_feature(business_id, base_feature):
        if user["role"] != "platform_admin":
            _, plan = await get_business_plan(business_id)
            raise_entitlement_error("FEATURE_NOT_INCLUDED", feature=base_feature, module=module_slug, currentPlan=(plan or {}).get("code") or (plan or {}).get("slug"))
        await db.business_entitlement_overrides.update_one(
            {"business_id": business_id, "feature_code": base_feature},
            {"$set": {"enabled": True, "reason": data.override_reason or "Platform admin module override", "updated_by": user["id"], "updated_at": datetime.now(timezone.utc).isoformat()}, "$setOnInsert": {"id": str(ObjectId()), "created_at": datetime.now(timezone.utc).isoformat()}},
            upsert=True,
        )
        await create_audit_log(business_id, user["id"], user["email"], "overridden", "entitlement", base_feature, {"module": module_slug, "enabled": True})
    if data.enabled:
        existing_enabled = await db.business_modules.count_documents({"business_id": business_id, "enabled": True, "module_slug": {"$ne": module_slug}})
        if user["role"] != "platform_admin":
            await enforce_limit(business_id, "modules.max", existing_enabled)
        else:
            try:
                await enforce_limit(business_id, "modules.max", existing_enabled)
            except HTTPException:
                await db.business_limit_overrides.update_one(
                    {"business_id": business_id, "limit_code": "modules.max"},
                    {"$set": {"value": "unlimited", "reason": data.override_reason or "Platform admin module limit override", "updated_by": user["id"], "updated_at": datetime.now(timezone.utc).isoformat()}, "$setOnInsert": {"id": str(ObjectId()), "created_at": datetime.now(timezone.utc).isoformat()}},
                    upsert=True,
                )
    update = {"enabled": data.enabled, "explicit_toggle": True}
    if data.config:
        update["config"] = data.config
    await db.business_modules.update_one({"business_id": business_id, "module_slug": module_slug}, {"$set": update}, upsert=True)
    await create_audit_log(business_id, user["id"], user["email"], "toggled", "module", module_slug, {"enabled": data.enabled})
    return {"message": f"Module {module_slug} {'enabled' if data.enabled else 'disabled'}"}

"""Third-party integrations. Mounted at /api/integrations."""

import secret_box
from bson import ObjectId
from datetime import datetime, timezone
from fastapi import APIRouter, HTTPException, Request
from platform_rbac import has_platform_permission, is_platform_staff
from pos_access import management_role
from core.audit import create_audit_log
from core.catalog import CORE_FEATURE_MODULES
from core.database import db
from core.entitlements import require_business_module_enabled
from core.models import IntegrationCreate, IntegrationUpdate
from core.security import get_current_user, require_business_admin_scope, require_record_owner_candidate

integration_router = APIRouter(prefix="/integrations", tags=["integrations"])

@integration_router.get("/business/{business_id}")
async def list_integrations(business_id: str, request: Request):
    user = await get_current_user(request)
    business = await require_business_admin_scope(user, business_id, permission="businesses.read")
    if not is_platform_staff(user):
        await require_business_module_enabled(business_id, CORE_FEATURE_MODULES["integrations"])
    rows = await db.integrations.find({"business_id": business_id}, {"_id": 0}).to_list(100)
    can_read_secrets = has_platform_permission(user, "integrations.secrets.read") if is_platform_staff(user) else management_role(user, business_id, local_owner=business.get("owner_id") == user.get("id")) == "business_owner"
    # Integration credentials are for owners only; other members see status, not secrets.
    return [secret_box.present(row, reveal=can_read_secrets) for row in rows]

@integration_router.post("/business/{business_id}")
async def create_integration(business_id: str, data: IntegrationCreate, request: Request):
    user = await get_current_user(request)
    await require_business_admin_scope(user, business_id, permission="integrations.write", owner_only=True)
    if not is_platform_staff(user):
        await require_business_module_enabled(business_id, CORE_FEATURE_MODULES["integrations"])
    doc = {"id": str(ObjectId()), "business_id": business_id, "slug": data.slug, "name": data.name, "type": data.type, "status": "inactive", **secret_box.seal_config(data.config), "webhook_url": "", "created_at": datetime.now(timezone.utc).isoformat(), "updated_at": datetime.now(timezone.utc).isoformat()}
    await db.integrations.insert_one(doc)
    await create_audit_log(business_id, user["id"], user["email"], "created", "integration", doc["id"], {"name": data.name})
    return secret_box.present(doc, reveal=True)

@integration_router.put("/{integration_id}")
async def update_integration(integration_id: str, data: IntegrationUpdate, request: Request):
    user = await get_current_user(request)
    require_record_owner_candidate(user, "integrations.write")
    existing = await db.integrations.find_one({"id": integration_id}, {"_id": 0, "business_id": 1})
    if not existing:
        raise HTTPException(status_code=404, detail="Integration not found")
    await require_business_admin_scope(user, existing.get("business_id"), permission="integrations.write", owner_only=True)
    if not is_platform_staff(user):
        await require_business_module_enabled(existing.get("business_id"), CORE_FEATURE_MODULES["integrations"])
    update_data = {k: v for k, v in data.model_dump().items() if v is not None}
    changed_fields = sorted(update_data)
    if "config" in update_data:
        update_data.update(secret_box.seal_config(update_data.pop("config")))
    update_data["updated_at"] = datetime.now(timezone.utc).isoformat()
    result = await db.integrations.update_one({"id": integration_id}, {"$set": update_data})
    if result.matched_count == 0:
        raise HTTPException(status_code=404, detail="Integration not found")
    # Credentials are never written to the audit trail, only which fields changed.
    await create_audit_log(existing.get("business_id"), user["id"], user["email"], "updated", "integration", integration_id, {"fields": changed_fields})
    return secret_box.present(await db.integrations.find_one({"id": integration_id}, {"_id": 0}), reveal=True)

@integration_router.delete("/{integration_id}")
async def delete_integration(integration_id: str, request: Request):
    user = await get_current_user(request)
    require_record_owner_candidate(user, "integrations.write")
    intg = await db.integrations.find_one({"id": integration_id})
    if not intg:
        raise HTTPException(status_code=404, detail="Integration not found")
    await require_business_admin_scope(user, intg.get("business_id"), permission="integrations.write", owner_only=True)
    if not is_platform_staff(user):
        await require_business_module_enabled(intg.get("business_id"), CORE_FEATURE_MODULES["integrations"])
    await db.integrations.delete_one({"id": integration_id})
    await create_audit_log(intg["business_id"], user["id"], user["email"], "deleted", "integration", integration_id, {"before": {"name": intg.get("name"), "slug": intg.get("slug")}})
    return {"message": "Integration deleted"}

"""Reading the activity log. Mounted at /api/audit-logs."""

from fastapi import APIRouter, Query, Request
from platform_rbac import is_platform_staff
from typing import Optional
from core.catalog import CORE_FEATURE_MODULES
from core.database import db
from core.entitlements import require_business_module_enabled
from core.security import get_current_user, require_business_admin_scope, require_platform_permission

audit_router = APIRouter(prefix="/audit-logs", tags=["audit-logs"])

@audit_router.get("/business/{business_id}")
async def list_audit_logs(business_id: str, request: Request, limit: int = Query(50, ge=1, le=200), skip: int = Query(0, ge=0), entity_type: Optional[str] = None):
    user = await get_current_user(request)
    await require_business_admin_scope(user, business_id, permission="audit.read")
    if not is_platform_staff(user):
        await require_business_module_enabled(business_id, CORE_FEATURE_MODULES["audit_logs"])
    query = {"business_id": business_id}
    if entity_type:
        query["entity_type"] = entity_type
    logs = await db.audit_logs.find(query, {"_id": 0}).sort([("created_at", -1), ("id", 1)]).skip(skip).limit(limit).to_list(limit)
    total = await db.audit_logs.count_documents(query)
    return {"logs": logs, "total": total}

@audit_router.get("")
async def list_all_audit_logs(request: Request, limit: int = Query(50, ge=1, le=200), skip: int = Query(0, ge=0), entity_type: Optional[str] = None):
    user = await get_current_user(request)
    require_platform_permission(user, "audit.read")
    query = {"entity_type": entity_type} if entity_type else {}
    logs = await db.audit_logs.find(query, {"_id": 0}).sort([("created_at", -1), ("id", 1)]).skip(skip).limit(limit).to_list(limit)
    total = await db.audit_logs.count_documents(query)
    return {"logs": logs, "total": total}

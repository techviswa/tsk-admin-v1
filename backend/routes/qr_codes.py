"""QR codes for tables and menus. Mounted at /api/qr-codes."""

import base64
import os
import qrcode
import secrets
from bson import ObjectId
from datetime import datetime, timezone
from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import RedirectResponse
from io import BytesIO
from platform_rbac import is_platform_staff
from typing import Optional
from core.audit import create_audit_log
from core.catalog import CORE_FEATURE_MODULES
from core.database import db
from core.entitlements import enforce_limit, require_business_module_enabled, require_module_for_business_scope
from core.models import QRCodeCreate, QRCodeUpdate
from core.config import PRODUCTION_CONFIG_STATUS
from core.security import get_current_user, require_business_management, require_platform_permission, validate_business_access

qr_code_router = APIRouter(prefix="/qr-codes", tags=["qr-codes"])

def public_api_base_url(request: Request) -> str:
    """The address printed inside dynamic QR codes. It must be Taskoora's own domain, never the hosting
    provider's: codes are printed and stuck on tables, and would all stop working if the hosting moved."""
    configured = (os.environ.get("PUBLIC_API_BASE_URL") or "").strip().rstrip("/")
    if not configured and PRODUCTION_CONFIG_STATUS.get("production"):
        # The console's address also serves the API under /api.
        configured = (os.environ.get("FRONTEND_URL") or "").split(",")[0].strip().rstrip("/")
    return (configured or str(request.base_url).rstrip("/")) + "/api"


async def require_qr_management(user: dict, business_id: str) -> None:
    """Changing a QR code needs owner or manager authority in that business (or Taskoora staff). A person who
    manages one restaurant but is only staff at another must not be able to repoint the other's codes."""
    if is_platform_staff(user):
        require_platform_permission(user, "businesses.write")  # read-only staff roles cannot change codes
        await validate_business_access(user, business_id)
        return
    if not business_id:
        raise HTTPException(status_code=403, detail="Insufficient permissions")
    await require_business_management(user, business_id)

def qr_code_payload(doc: dict, request: Request) -> str:
    if doc.get("type") == "dynamic":
        token = doc.get("token")
        token_suffix = f"?token={token}" if token else ""
        return f"{public_api_base_url(request)}/qr-codes/{doc['id']}/scan{token_suffix}"
    return doc.get("target_url", "")

def qr_code_data_url(payload: str) -> str:
    qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M, box_size=8, border=3)
    qr.add_data(payload)
    qr.make(fit=True)
    image = qr.make_image(fill_color="black", back_color="white")
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    encoded = base64.b64encode(buffer.getvalue()).decode("ascii")
    return f"data:image/png;base64,{encoded}"

def qr_code_response(doc: dict, request: Request) -> dict:
    public_payload = qr_code_payload(doc, request)
    return {
        **doc,
        "payload_url": public_payload,
        "image_data_url": qr_code_data_url(public_payload),
    }

def validate_qr_code_type(value: str) -> str:
    normalized = (value or "dynamic").lower()
    if normalized not in ["static", "dynamic"]:
        raise HTTPException(status_code=400, detail="QR code type must be static or dynamic")
    return normalized

def validate_qr_status(value: str) -> str:
    normalized = (value or "active").lower()
    if normalized not in ["active", "inactive"]:
        raise HTTPException(status_code=400, detail="QR code status must be active or inactive")
    return normalized

def validate_target_url(value: str) -> str:
    value = (value or "").strip()
    if not value:
        raise HTTPException(status_code=400, detail="target_url is required")
    if not value.startswith(("http://", "https://")):
        raise HTTPException(status_code=400, detail="target_url must start with http:// or https://")
    return value

async def validate_qr_code_ownership(business_id: str, outlet_id: str = ""):
    if not business_id:
        raise HTTPException(status_code=400, detail="business_id is required for QR codes")
    business = await db.businesses.find_one({"id": business_id}, {"_id": 0, "id": 1})
    if not business:
        raise HTTPException(status_code=404, detail="Business not found")
    if outlet_id:
        outlet = await db.outlets.find_one({"id": outlet_id}, {"_id": 0, "business_id": 1})
        if not outlet:
            raise HTTPException(status_code=404, detail="Outlet not found")
        if outlet.get("business_id") != business_id:
            raise HTTPException(status_code=400, detail="Outlet does not belong to the selected business")

@qr_code_router.get("")
async def list_qr_codes(
    request: Request,
    business_id: Optional[str] = Query(None),
    outlet_id: Optional[str] = Query(None),
    qr_restaurant_id: Optional[str] = Query(None),
):
    user = await get_current_user(request)
    if business_id:
        await validate_business_access(user, business_id)
    await require_module_for_business_scope(user, business_id, CORE_FEATURE_MODULES["qr_codes"])
    query = {}
    if business_id:
        query["business_id"] = business_id
    elif not is_platform_staff(user):
        query["business_id"] = {"$in": user.get("business_ids", [])}
    if outlet_id:
        query["outlet_id"] = outlet_id
    if qr_restaurant_id:
        query["qr_restaurant_id"] = qr_restaurant_id
    rows = await db.qr_codes.find(query, {"_id": 0}).sort("created_at", -1).to_list(500)
    # Drawing hundreds of code images takes seconds; in a worker thread it does not hold up other requests.
    return await run_in_threadpool(lambda: [qr_code_response(row, request) for row in rows])

@qr_code_router.post("")
async def create_qr_code(data: QRCodeCreate, request: Request):
    user = await get_current_user(request)
    await require_qr_management(user, data.business_id or "")
    qr_type = validate_qr_code_type(data.type)
    target_url = validate_target_url(data.target_url)
    status = validate_qr_status(data.status)
    await validate_qr_code_ownership(data.business_id or "", data.outlet_id or "")
    await validate_business_access(user, data.business_id)
    await require_business_module_enabled(data.business_id, CORE_FEATURE_MODULES["qr_codes"])
    if data.business_id and not is_platform_staff(user):
        await enforce_limit(data.business_id, "qr_codes.max", await db.qr_codes.count_documents({"business_id": data.business_id}))
    now_ts = datetime.now(timezone.utc).isoformat()
    doc = {
        "id": str(ObjectId()),
        "name": data.name,
        "type": qr_type,
        "target_url": target_url,
        "business_id": data.business_id,
        "outlet_id": data.outlet_id or "",
        "qr_restaurant_id": data.qr_restaurant_id or "",
        "description": data.description,
        "status": status,
        "token": secrets.token_urlsafe(12) if qr_type == "dynamic" else "",
        "scan_count": 0,
        "last_scan_at": None,
        "created_by": user["id"],
        "created_at": now_ts,
        "updated_at": now_ts,
    }
    await db.qr_codes.insert_one(doc)
    await create_audit_log(doc.get("business_id") or None, user["id"], user["email"], "created", "qr_code", doc["id"], {"name": doc["name"], "type": doc["type"]})
    return qr_code_response({k: v for k, v in doc.items() if k != "_id"}, request)

@qr_code_router.get("/{code_id}")
async def get_qr_code(code_id: str, request: Request):
    user = await get_current_user(request)
    doc = await db.qr_codes.find_one({"id": code_id}, {"_id": 0})
    if not doc:
        raise HTTPException(status_code=404, detail="QR code not found")
    if not doc.get("business_id") and not is_platform_staff(user):
        raise HTTPException(status_code=404, detail="QR code not found")  # a code with no business is Taskoora's own
    await validate_business_access(user, doc.get("business_id"))
    await require_business_module_enabled(doc.get("business_id"), CORE_FEATURE_MODULES["qr_codes"])
    return qr_code_response(doc, request)

@qr_code_router.put("/{code_id}")
async def update_qr_code(code_id: str, data: QRCodeUpdate, request: Request):
    user = await get_current_user(request)
    update_data = {k: v for k, v in data.model_dump().items() if v is not None}
    if "type" in update_data:
        update_data["type"] = validate_qr_code_type(update_data["type"])
    if "target_url" in update_data:
        update_data["target_url"] = validate_target_url(update_data["target_url"])
    if "status" in update_data:
        update_data["status"] = validate_qr_status(update_data["status"])
    existing = await db.qr_codes.find_one({"id": code_id}, {"_id": 0})
    if not existing:
        raise HTTPException(status_code=404, detail="QR code not found")
    target_business_id = update_data.get("business_id", existing.get("business_id", ""))
    target_outlet_id = update_data.get("outlet_id", existing.get("outlet_id", ""))
    await require_qr_management(user, existing.get("business_id") or "")
    await require_qr_management(user, target_business_id or "")
    await validate_qr_code_ownership(target_business_id, target_outlet_id)
    await require_business_module_enabled(target_business_id, CORE_FEATURE_MODULES["qr_codes"])
    update_data["updated_at"] = datetime.now(timezone.utc).isoformat()
    result = await db.qr_codes.update_one({"id": code_id}, {"$set": update_data})
    if result.matched_count == 0:
        raise HTTPException(status_code=404, detail="QR code not found")
    doc = await db.qr_codes.find_one({"id": code_id}, {"_id": 0})
    await create_audit_log(doc.get("business_id") or None, user["id"], user["email"], "updated", "qr_code", code_id, update_data)
    return qr_code_response(doc, request)

@qr_code_router.post("/{code_id}/regenerate")
async def regenerate_qr_code(code_id: str, request: Request):
    user = await get_current_user(request)
    doc = await db.qr_codes.find_one({"id": code_id}, {"_id": 0})
    if not doc:
        raise HTTPException(status_code=404, detail="QR code not found")
    await require_qr_management(user, doc.get("business_id") or "")
    await require_business_module_enabled(doc.get("business_id"), CORE_FEATURE_MODULES["qr_codes"])
    if doc.get("type") != "dynamic":
        raise HTTPException(status_code=400, detail="Only dynamic QR links can be regenerated")
    update_data = {
        "token": secrets.token_urlsafe(12),
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    await db.qr_codes.update_one({"id": code_id}, {"$set": update_data})
    updated = await db.qr_codes.find_one({"id": code_id}, {"_id": 0})
    await create_audit_log(updated.get("business_id") or None, user["id"], user["email"], "regenerated", "qr_code", code_id)
    return qr_code_response(updated, request)

@qr_code_router.delete("/{code_id}")
async def delete_qr_code(code_id: str, request: Request):
    user = await get_current_user(request)
    doc = await db.qr_codes.find_one({"id": code_id}, {"_id": 0})
    if not doc:
        raise HTTPException(status_code=404, detail="QR code not found")
    await require_qr_management(user, doc.get("business_id") or "")
    await require_business_module_enabled(doc.get("business_id"), CORE_FEATURE_MODULES["qr_codes"])
    await db.qr_codes.delete_one({"id": code_id})
    await create_audit_log(doc.get("business_id") or None, user["id"], user["email"], "deleted", "qr_code", code_id)
    return {"message": "QR code deleted"}

@qr_code_router.get("/{code_id}/scan")
async def scan_qr_code(code_id: str, token: Optional[str] = Query(None)):
    doc = await db.qr_codes.find_one({"id": code_id}, {"_id": 0})
    if not doc or doc.get("status") != "active":
        raise HTTPException(status_code=404, detail="QR code not found")
    if doc.get("token") and token != doc.get("token"):
        raise HTTPException(status_code=404, detail="QR code not found")
    now_ts = datetime.now(timezone.utc).isoformat()
    await db.qr_codes.update_one({"id": code_id}, {"$inc": {"scan_count": 1}, "$set": {"last_scan_at": now_ts}})
    return RedirectResponse(doc.get("target_url", "/"))

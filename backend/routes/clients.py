"""Taskoora's customers (owner contacts). Mounted at /api/clients."""

import re
from bson import ObjectId
from business_assignments import recover_business_assignments
from datetime import datetime, timezone
from fastapi import APIRouter, HTTPException, Query, Request
from platform_rbac import is_platform_staff
from typing import Optional
from core.audit import create_audit_log
from core.database import db
from core.models import ClientCreate, ClientUpdate
from core.security import get_current_user

client_router = APIRouter(prefix="/clients", tags=["clients"])

CLIENT_STATUSES = ["active", "trial", "suspended", "inactive"]

async def hydrate_client_businesses(client_doc: dict) -> dict:
    business_ids = client_doc.get("business_ids") or []
    businesses = []
    if business_ids:
        businesses = await db.businesses.find({"id": {"$in": business_ids}}, {"_id": 0, "id": 1, "name": 1, "type": 1, "plan": 1, "status": 1}).to_list(100)
    return {
        **client_doc,
        "assigned_businesses": businesses,
        "assigned_business_count": len(businesses),
    }

async def validate_client_business_ids(user: dict, business_ids: list[str]):
    if not business_ids:
        # A client with no business belongs to the platform; only platform staff may create or manage one.
        if not is_platform_staff(user):
            raise HTTPException(status_code=403, detail="Assign the client to one of your businesses")
        return
    rows = await db.businesses.find({"id": {"$in": business_ids}}, {"_id": 0, "id": 1}).to_list(len(set(business_ids)))
    found = {row["id"] for row in rows}
    missing = [business_id for business_id in business_ids if business_id not in found]
    if missing:
        raise HTTPException(status_code=400, detail=f"Unknown business ids: {', '.join(missing)}")
    if not is_platform_staff(user):
        allowed = set(user.get("business_ids", []))
        denied = [business_id for business_id in business_ids if business_id not in allowed]
        if denied:
            raise HTTPException(status_code=403, detail="Business access denied")

@client_router.get("")
async def list_clients(request: Request, business_id: Optional[str] = Query(None), status: Optional[str] = Query(None), search: Optional[str] = Query(None)):
    user = await get_current_user(request)
    query = {}
    if business_id:
        await validate_client_business_ids(user, [business_id])
        query["business_ids"] = business_id
    elif not is_platform_staff(user):
        query["business_ids"] = {"$in": user.get("business_ids", [])}
    if status and status != "all":
        query["status"] = status
    if search:
        query["$or"] = [
            {"owner_name": {"$regex": re.escape(search), "$options": "i"}},
            {"email": {"$regex": re.escape(search), "$options": "i"}},
            {"phone": {"$regex": re.escape(search), "$options": "i"}},
        ]
    rows = await db.clients.find(query, {"_id": 0}).sort("created_at", -1).to_list(500)
    return [await hydrate_client_businesses(row) for row in rows]

@client_router.post("")
async def create_client(data: ClientCreate, request: Request):
    user = await get_current_user(request)
    if user["role"] not in ["platform_admin", "business_owner", "manager"]:
        raise HTTPException(status_code=403, detail="Insufficient permissions")
    status = (data.status or "active").lower()
    if status not in CLIENT_STATUSES:
        raise HTTPException(status_code=400, detail=f"status must be one of: {', '.join(CLIENT_STATUSES)}")
    business_ids = list(dict.fromkeys(data.business_ids or []))
    await validate_client_business_ids(user, business_ids)
    email = (data.email or "").strip().lower()
    if email and await db.clients.find_one({"email": email}):
        raise HTTPException(status_code=400, detail="Client email already exists")
    now_ts = datetime.now(timezone.utc).isoformat()
    doc = {
        "id": str(ObjectId()),
        "owner_name": data.owner_name.strip(),
        "email": email,
        "phone": data.phone.strip(),
        "status": status,
        "business_ids": business_ids,
        "notes": data.notes,
        "created_by": user["id"],
        "created_at": now_ts,
        "updated_at": now_ts,
    }
    await db.clients.insert_one(doc)
    await create_audit_log(business_ids[0] if business_ids else None, user["id"], user["email"], "created", "client", doc["id"], {"owner_name": doc["owner_name"], "email": email})
    return await hydrate_client_businesses({k: v for k, v in doc.items() if k != "_id"})

@client_router.put("/{client_id}")
async def update_client(client_id: str, data: ClientUpdate, request: Request):
    user = await get_current_user(request)
    if user["role"] not in ["platform_admin", "business_owner", "manager"]:
        raise HTTPException(status_code=403, detail="Insufficient permissions")
    existing = await db.clients.find_one({"id": client_id}, {"_id": 0})
    if not existing:
        raise HTTPException(status_code=404, detail="Client not found")
    update_data = {k: v for k, v in data.model_dump().items() if v is not None}
    original_business_ids = await recover_business_assignments(db, existing, update_data, platform_admin=user["role"] == "platform_admin")
    await validate_client_business_ids(user, original_business_ids if user["role"] == "platform_admin" else existing.get("business_ids", []))
    if "email" in update_data:
        update_data["email"] = (update_data["email"] or "").strip().lower()
        if update_data["email"]:
            duplicate = await db.clients.find_one({"email": update_data["email"], "id": {"$ne": client_id}})
            if duplicate:
                raise HTTPException(status_code=400, detail="Client email already exists")
    if "status" in update_data:
        update_data["status"] = (update_data["status"] or "active").lower()
        if update_data["status"] not in CLIENT_STATUSES:
            raise HTTPException(status_code=400, detail=f"status must be one of: {', '.join(CLIENT_STATUSES)}")
    if "business_ids" in update_data:
        update_data["business_ids"] = list(dict.fromkeys(update_data["business_ids"] or []))
        await validate_client_business_ids(user, update_data["business_ids"])
    update_data["updated_at"] = datetime.now(timezone.utc).isoformat()
    await db.clients.update_one({"id": client_id}, {"$set": update_data})
    await create_audit_log((update_data.get("business_ids") or existing.get("business_ids") or [None])[0], user["id"], user["email"], "updated", "client", client_id, update_data)
    updated = await db.clients.find_one({"id": client_id}, {"_id": 0})
    return await hydrate_client_businesses(updated)

@client_router.delete("/{client_id}")
async def delete_client(client_id: str, request: Request):
    user = await get_current_user(request)
    if user["role"] not in ["platform_admin", "business_owner"]:
        raise HTTPException(status_code=403, detail="Insufficient permissions")
    existing = await db.clients.find_one({"id": client_id}, {"_id": 0})
    if not existing:
        raise HTTPException(status_code=404, detail="Client not found")
    original_business_ids = await recover_business_assignments(db, existing, {}, platform_admin=user["role"] == "platform_admin")
    await validate_client_business_ids(user, original_business_ids if user["role"] == "platform_admin" else existing.get("business_ids", []))
    await db.clients.delete_one({"id": client_id})
    await create_audit_log((existing.get("business_ids") or [None])[0], user["id"], user["email"], "deleted", "client", client_id)
    return {"message": "Client deleted"}

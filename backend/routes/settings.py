"""Business settings. Mounted at /api/settings."""

from bson import ObjectId
from datetime import datetime, timezone
from fastapi import APIRouter, HTTPException, Query, Request
from platform_rbac import is_platform_staff
from typing import Optional
from core.audit import create_audit_log
from core.catalog import CORE_FEATURE_MODULES
from core.database import db
from core.entitlements import require_business_module_enabled
from core.models import SettingUpdate
from core.security import get_current_user, require_business_admin_scope

settings_router = APIRouter(prefix="/settings", tags=["settings"])
SETTING_CATEGORIES = {**dict.fromkeys(['timezone', 'currency', 'language', 'date_format'], 'general'),
                      **dict.fromkeys(['email_notifications', 'sms_notifications', 'push_notifications'], 'notifications'),
                      **dict.fromkeys(['primary_color', 'business_tagline'], 'branding')}

@settings_router.get("/business/{business_id}")
async def list_settings(business_id: str, request: Request, category: Optional[str] = Query(None)):
    user = await get_current_user(request)
    await require_business_admin_scope(user, business_id, permission="settings.read")
    if not is_platform_staff(user):
        await require_business_module_enabled(business_id, CORE_FEATURE_MODULES["settings"])
    query = {"business_id": business_id}
    if category:
        query["category"] = category
    return await db.settings.find(query, {"_id": 0}).to_list(200)

@settings_router.put("/business/{business_id}/{key}")
async def update_setting(business_id: str, key: str, data: SettingUpdate, request: Request):
    user = await get_current_user(request)
    await require_business_admin_scope(user, business_id, permission="settings.write")
    if not is_platform_staff(user):
        await require_business_module_enabled(business_id, CORE_FEATURE_MODULES["settings"])
    existing = await db.settings.find_one({"business_id": business_id, "key": key}, {"_id": 1})
    if not existing and key not in SETTING_CATEGORIES:
        raise HTTPException(404, "Setting not found")
    if key.endswith('_notifications') and data.value not in {'true', 'false'}:
        raise HTTPException(422, 'Notification preferences must be true or false')
    setting_id = existing['_id'] if existing else f'setting:{business_id}:{key}'
    await db.settings.update_one({'_id': setting_id}, {'$set': {'value': data.value, 'updated_at': datetime.now(timezone.utc).isoformat()},
        '$setOnInsert': {'id': str(ObjectId()), 'business_id': business_id, 'key': key, 'category': SETTING_CATEGORIES.get(key, 'general'),
                         'label': key.replace('_', ' ').title(), 'type': 'boolean' if key.endswith('_notifications') else 'text'}}, upsert=True)
    await create_audit_log(business_id, user["id"], user["email"], "updated", "setting", key, {"value": data.value})
    return {"message": "Setting updated"}

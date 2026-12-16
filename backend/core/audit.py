"""The activity log: every admin action is recorded here."""

from bson import ObjectId
from datetime import datetime, timezone
from pymongo.errors import DuplicateKeyError
from core.database import db

async def create_audit_log(business_id, user_id, user_email, action, entity_type, entity_id=None, details=None, operation_id=None):
    document = {
        "id": f"operation:{business_id}:{operation_id}" if operation_id else str(ObjectId()),
        "business_id": business_id,
        "user_id": user_id,
        "user_email": user_email,
        "action": action,
        "entity_type": entity_type,
        "entity_id": entity_id,
        "details": details or {},
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    if operation_id:
        document["_id"] = document["id"]
        try:
            await db.audit_logs.update_one({"id": document["id"]}, {"$setOnInsert": document}, upsert=True)
        except DuplicateKeyError:
            if not await db.audit_logs.find_one({"_id": document["_id"], "id": document["id"]}, {"_id": 1}):
                raise
    else:
        await db.audit_logs.insert_one(document)

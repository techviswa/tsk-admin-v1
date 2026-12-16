"""Short codes and URL-friendly names for businesses and outlets."""

from bson import ObjectId
from typing import Optional
from core.database import db


def make_outlet_code(prefix: str = "OUT") -> str:
    return f"{prefix}-{str(ObjectId())[-8:].upper()}"

def slugify(value: str) -> str:
    return "".join(ch if ch.isalnum() else "-" for ch in str(value or "").lower()).strip("-").replace("--", "-")

async def unique_business_slug(preferred_slug: str, fallback_slug: Optional[str] = None, existing_id: Optional[str] = None) -> str:
    base_slug = slugify(preferred_slug) or slugify(fallback_slug) or "business"
    candidate = base_slug
    suffix = 2
    while True:
        existing = await db.businesses.find_one({"slug": candidate}, {"_id": 0, "id": 1})
        if not existing or (existing_id and existing.get("id") == existing_id):
            return candidate
        candidate = f"{base_slug}-{suffix}"
        suffix += 1

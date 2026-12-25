"""Login throttling helpers for the AdminCore control plane.

Failed attempts are tracked per (email, client ip) and per email in MongoDB so the
limit survives restarts and is shared between API instances.
"""
from datetime import datetime, timedelta, timezone

MAX_FAILED_ATTEMPTS = 5            # per (email, client ip): stops one source guessing a password
MAX_ACCOUNT_FAILED_ATTEMPTS = 25   # per email from all sources: stops distributed guessing
LOCKOUT_WINDOW = timedelta(minutes=15)
# The per-account limit is deliberately higher than the per-source one. With a single shared limit of 5,
# anyone who knows an administrator's email address could lock that administrator out from anywhere.


def attempt_keys(email: str, ip: str) -> list:
    email = (email or "").strip().lower()
    return [f"acct:{email}", f"pair:{email}|{ip or 'unknown'}"]


def _limit_for(key: str) -> int:
    return MAX_ACCOUNT_FAILED_ATTEMPTS if key.startswith("acct:") else MAX_FAILED_ATTEMPTS


def _aware(value):
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


async def lockout_seconds_remaining(collection, email: str, ip: str, now=None) -> int:
    now = now or datetime.now(timezone.utc)
    worst = 0
    for key in attempt_keys(email, ip):
        doc = await collection.find_one({"_id": key})
        locked_until = _aware((doc or {}).get("locked_until"))
        if locked_until:
            worst = max(worst, int((locked_until - now).total_seconds()))
    return max(0, worst)


async def record_failed_attempt(collection, email: str, ip: str, now=None) -> bool:
    """Returns True when this attempt is the one that locks the whole account (from every address), so the
    caller can tell the account's owner once."""
    now = now or datetime.now(timezone.utc)
    account_locked_now = False
    for key in attempt_keys(email, ip):
        doc = await collection.find_one({"_id": key}) or {}
        window_start = _aware(doc.get("window_start"))
        if not window_start or now - window_start > LOCKOUT_WINDOW:
            doc = {}
            window_start = now
        count = doc.get("count", 0) + 1
        update = {"count": count, "window_start": window_start, "updated_at": now}
        if count >= _limit_for(key):
            update["locked_until"] = now + LOCKOUT_WINDOW
            account_locked_now = account_locked_now or (key.startswith("acct:") and count == _limit_for(key))
        await collection.update_one({"_id": key}, {"$set": update}, upsert=True)
    return account_locked_now


async def clear_failed_attempts(collection, email: str, ip: str) -> None:
    await collection.delete_many({"_id": {"$in": attempt_keys(email, ip)}})

"""Prove a new password really works on the POS, instead of only saying "saved".

After staff set a password here, the change is queued and sent to the POS. Once the POS confirms it,
this signs in to the POS with the exact password that was typed and signs straight out again, then
records the proven result on the user (shown in the Users list):

  checking  - waiting for the POS to take the change
  confirmed - the POS accepted the new password at sign-in
  rejected  - the POS refused it (shown in red so staff set it again)
  not_sent  - the change never reached the POS (the update failed)
  unknown   - the POS could not be asked (e.g. it was down); the change itself may still be fine

The typed password lives only in this task's memory for those seconds; it is never stored or logged.
"""

import asyncio
from datetime import datetime, timezone

import requests

SESSION_HEADER = "x-cf-session-id"  # how the POS identifies a session when signing out
WAIT_FOR_SYNC_SECONDS = 120


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def sign_in_and_out(base_url: str, email: str, password: str, pos_business_id: str | None) -> tuple[str, str]:
    """Returns (status, detail). Never raises."""
    body = {"email": email, "password": password}
    if pos_business_id:
        body["business_id"] = pos_business_id
    try:
        resp = requests.post(f"{base_url}/api/auth/login", json=body, timeout=30)
    except requests.RequestException as exc:
        return "unknown", f"The POS could not be reached ({exc.__class__.__name__})"
    if resp.status_code == 200:
        try:
            data = resp.json().get("data") or {}
            session_id = data.get("session_id") or data.get("sessionId")
            if session_id:
                requests.post(f"{base_url}/api/auth/logout", headers={SESSION_HEADER: session_id}, timeout=15)
        except (requests.RequestException, ValueError):
            pass  # the check itself succeeded; an unclosed session simply expires
        return "confirmed", "The POS accepted the new password"
    if resp.status_code == 401:
        return "rejected", "The POS refused the new password at sign-in"
    if resp.status_code == 429:
        return "unknown", "The POS is limiting sign-in attempts right now; try signing in a little later"
    return "unknown", f"The POS answered HTTP {resp.status_code}"


async def record(db, user_id: str, status: str, detail: str = "") -> None:
    await db.users.update_one({"id": user_id}, {"$set": {"pos_password_check": {"status": status, "detail": detail, "at": _now()}}})


async def check_after_sync(db, base_url: str, user_id: str, operation_id: str, password: str, logger,
                           wait_seconds: int = WAIT_FOR_SYNC_SECONDS, poll_seconds: float = 2.0) -> str:
    """Wait for the queued change to reach the POS, then prove the password works there."""
    await record(db, user_id, "checking", "Waiting for the POS to take the change")
    waited = 0.0
    while True:
        job = await db.pos_profile_jobs.find_one({"_id": user_id}, {"_id": 0, "status": 1, "event.operation_id": 1}) or {}
        same_change = (job.get("event") or {}).get("operation_id") == operation_id
        if not same_change:
            return "superseded"  # a newer change replaced this one; its own check will run
        if job.get("status") == "synced":
            break
        if job.get("status") in ("failed", "rejected") or waited >= wait_seconds:
            await record(db, user_id, "not_sent" if job.get("status") in ("failed", "rejected") else "unknown",
                         "The change has not reached the POS yet" if waited >= wait_seconds else "The POS did not take the change")
            return "not_sent"
        await asyncio.sleep(poll_seconds)
        waited += poll_seconds
    user = await db.users.find_one({"id": user_id}, {"_id": 0, "email": 1, "pos_links": 1, "pos_business_id": 1}) or {}
    pos_business_ids = [link.get("business_id") for link in (user.get("pos_links") or {}).values() if link.get("business_id")]
    if not pos_business_ids and user.get("pos_business_id"):
        pos_business_ids = [user["pos_business_id"]]
    results = []
    for pos_business_id in pos_business_ids or [None]:
        results.append(await asyncio.to_thread(sign_in_and_out, base_url, user.get("email", ""), password, pos_business_id))
    worst = next((r for r in results if r[0] == "rejected"), None) or next((r for r in results if r[0] == "unknown"), None) or results[0]
    await record(db, user_id, *worst)
    if worst[0] != "confirmed":
        logger.warning("POS password check for user %s: %s", user_id, worst[0])
    return worst[0]

"""Daily clean-up of records that are only useful for a short time.

Without it these collections grow for ever: every sync run writes a history row (thousands a day once there
are a few restaurants), and every "forgot password" request writes one too. A database that only grows gets
slower, makes the nightly backup heavier, and on a small plan eventually fills up.
Nothing here touches business data, payments, or the activity log.
"""
import asyncio
from datetime import datetime, timedelta, timezone

SYNC_HISTORY_DAYS = 30      # per-run sync history shown on the POS bridge screens
FINISHED_JOB_DAYS = 7       # change jobs that completed successfully
RESET_REQUEST_DAYS = 8      # password-reset and invitation links (an invitation is valid for 7 days)
RUN_EVERY_SECONDS = 24 * 3600


async def prune(db, now=None) -> dict:
    now = now or datetime.now(timezone.utc)
    before = lambda days: (now - timedelta(days=days)).isoformat()
    removed = {}
    result = await db.pos_bridge_sync_runs.delete_many({"created_at": {"$lt": before(SYNC_HISTORY_DAYS)}})
    removed["pos_bridge_sync_runs"] = result.deleted_count
    result = await db.pos_change_jobs.delete_many({"status": "synced", "finished_at": {"$lt": before(FINISHED_JOB_DAYS)}})
    removed["pos_change_jobs"] = result.deleted_count
    result = await db.password_resets.delete_many({"created_at": {"$lt": before(RESET_REQUEST_DAYS)}})
    removed["password_resets"] = result.deleted_count
    return removed


async def worker(db, logger, first_delay_seconds: float = 300):
    await asyncio.sleep(first_delay_seconds)  # let the server finish starting before any extra database work
    while True:
        try:
            removed = await prune(db)
            if any(removed.values()):
                logger.info("Housekeeping removed old records: %s", removed)
        except Exception:
            logger.exception("Housekeeping failed; it will run again tomorrow")
        await asyncio.sleep(RUN_EVERY_SECONDS)

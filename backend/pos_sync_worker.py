"""Durable receipt and retry processing for authenticated POS change notifications."""
import asyncio
import logging
from datetime import datetime, timedelta, timezone
from uuid import uuid4
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError
from pos_retry import rate_limit_delay


class PosImportError(Exception):
    def __init__(self, detail):
        self.detail = detail
        super().__init__(str(detail))


class RejectedSyncUpdate(Exception):
    """A confirmed validation rejection before any profile target was applied."""
    def __init__(self, detail):
        self.detail = detail
        super().__init__(str(detail))


def timestamp():
    return datetime.now(timezone.utc).isoformat()


def failed_long_enough(job, seconds):
    finished = job.get("finished_at") or job.get("updated_at")
    try:
        finished_at = datetime.fromisoformat(str(finished).replace("Z", "+00:00"))
    except ValueError:
        return True
    if finished_at.tzinfo is None:
        finished_at = finished_at.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc) - finished_at >= timedelta(seconds=seconds)


class PosSyncWorker:
    def __init__(self, collection, processor, ready=None, timeout_seconds=300, resources=None):
        self.collection = collection
        self.processor = processor
        self.ready = ready
        self.timeout_seconds = timeout_seconds
        self.resources = resources

    async def enqueue_snapshot(self, resource, business_id, fresh_for_seconds=0, priority=0):
        job_id = f"pos-snapshot:{business_id}:{resource}"
        now = timestamp()
        if fresh_for_seconds:
            recent = await self.collection.find_one({"_id": job_id})
            if recent and recent.get("status") == "failed" and not failed_long_enough(recent, fresh_for_seconds):
                # A list refresh must not restart an exhausted retry budget straight away; once the same
                # freshness window has passed since it gave up, it is tried again so an outage cannot
                # stop a resource from syncing forever. Explicit refreshes (fresh_for_seconds=0) retry now.
                return recent
            cutoff = (datetime.now(timezone.utc) - timedelta(seconds=fresh_for_seconds)).isoformat()
            if recent and recent.get("status") == "synced" and (recent.get("finished_at") or "") >= cutoff:
                return recent
        try:
            return await self.collection.find_one_and_update(
                {"_id": job_id, "status": {"$nin": ["pending", "retrying", "running"]}},
                {"$set": {"id": job_id, "resource": resource, "business_id": business_id,
                          "event": {"action": "snapshot"}, "status": "pending", "attempts": 0,
                          "max_attempts": 5, "run_after": now, "created_at": now,
                          "priority": priority,
                          "updated_at": now, "last_error": None},
                 "$unset": {"result": "", "finished_at": "", "lease": "", "lease_until": ""}},
                upsert=True, return_document=ReturnDocument.AFTER,
            )
        except DuplicateKeyError:
            # The stable ID makes concurrent clicks reuse an already active job.
            if priority:
                await self.collection.update_one({'_id': job_id}, {'$max': {'priority': priority}})
            return await self.collection.find_one({"_id": job_id})

    async def enqueue(self, event_id, resource, business_id, event=None):
        job_id = f"pos-change:{event_id}"
        await self.collection.update_one(
            {"_id": job_id},
            {"$setOnInsert": {
                "id": job_id, "resource": resource, "business_id": business_id,
                "event": event,
                "priority": 200 if resource == 'privacy-erasures' else 100,
                "status": "pending", "attempts": 0, "max_attempts": 5,
                "run_after": timestamp(), "created_at": timestamp(),
            }}, upsert=True,
        )
        job = await self.collection.find_one({"_id": job_id}, {"_id": 0})
        if job["business_id"] != business_id or job["resource"] != resource:
            raise ValueError("POS event ID was already used for another business or resource")
        if job.get("event") != event:
            raise ValueError("POS event ID was replayed with different event content")
        return job

    async def run_once(self):
        if self.ready is not None and not await self.ready():
            return None
        now = timestamp()
        lease = str(uuid4())
        claim_query = {"$or": [
                {"status": {"$in": ["pending", "retrying"]}, "run_after": {"$lte": now}},
                {"status": "running", "lease_until": {"$lte": now}},
            ]}
        if self.resources:
            claim_query['resource'] = {'$in': list(self.resources)}
        job = await self.collection.find_one_and_update(
            claim_query,
            {"$set": {"status": "running", "lease": lease, "updated_at": now,
                       "lease_until": (datetime.now(timezone.utc) + timedelta(seconds=self.timeout_seconds + 60)).isoformat()},
             "$inc": {"attempts": 1}},
            sort=[("priority", -1), ("run_after", 1)], return_document=ReturnDocument.AFTER,
        )
        if not job:
            return None
        try:
            if job["attempts"] > job.get("max_attempts", 5):
                raise RuntimeError("Sync retry limit reached after worker restart")
            args = (job["resource"], job["business_id"], job["event"]) if job.get("event") else (job["resource"], job["business_id"])
            result = await asyncio.wait_for(self.processor(*args), timeout=self.timeout_seconds)
            if result.get("error_count", 0) or result.get("status") != "success":
                raise PosImportError(result.get("errors") or "POS import failed")
            update = {"status": "synced", "result": result, "last_error": None, "finished_at": timestamp()}
        except RejectedSyncUpdate as exc:
            update = {"status": "rejected", "last_error": exc.detail, "finished_at": timestamp()}
        except Exception as exc:
            detail = getattr(exc, "detail", None) or str(exc) or type(exc).__name__
            cooldown = rate_limit_delay(detail)
            if isinstance(detail, dict) and detail.get("code") == "POS_IMPORT_BUSY":
                cooldown = max(cooldown, 5)
            retry = bool(cooldown) or job["attempts"] < job.get("max_attempts", 5)
            update = {"status": "retrying" if retry else "failed", "last_error": detail,
                      "run_after": (datetime.now(timezone.utc) + timedelta(seconds=max(cooldown, min(300, 5 * 2 ** min(job["attempts"], 6))))).isoformat()}
            if cooldown:
                update["attempts"] = job["attempts"] - 1
        update["updated_at"] = timestamp()
        await self.collection.update_one({"_id": job["_id"], "lease": lease},
                                         {"$set": update, "$unset": {"lease": "", "lease_until": ""}})
        return update

    async def run_forever(self):
        while True:
            try:
                await self.run_once()
            except Exception:
                logging.exception("POS sync worker failed; pending jobs remain in MongoDB")
            await asyncio.sleep(2)

"""Owner emails never promote non-owners; staff cancellation keeps paid time; scheduled cancellations complete."""
import os
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException

import saas_billing
import subscription_lifecycle
from testing_support import patch_shared_multiple

with patch.dict(os.environ, {"MONGO_URL": "mongodb://127.0.0.1:27017", "DB_NAME": "admincore_owner_cancel_tests"}):
    import server

ADMIN = {"id": "root", "email": "root@x.com", "role": "platform_admin", "business_ids": []}
FUTURE = (datetime.now(timezone.utc) + timedelta(days=20)).isoformat()


class Cursor:
    def __init__(self, rows):
        self.rows = rows

    def __aiter__(self):
        async def gen():
            for row in self.rows:
                yield row
        return gen()


def users_db(user):
    return SimpleNamespace(users=SimpleNamespace(find_one=AsyncMock(return_value=user), update_one=AsyncMock(), insert_one=AsyncMock()),
                           businesses=SimpleNamespace(find=lambda *a, **k: Cursor([{"name": "Dosa Hut"}])))


class OwnerEmailTests(unittest.IsolatedAsyncioTestCase):
    async def check(self, user, confirmed=False, actor=ADMIN, business_id=None):
        db = users_db(user)
        with patch_shared_multiple(db=db):
            await server.require_owner_email_allowed("a@x.com", confirmed, actor, business_id)
        return db

    async def test_new_email_and_the_same_owner_retrying_are_fine(self):
        await self.check(None)
        await self.check({"id": "u", "role": "business_owner", "business_ids": ["b1"]}, business_id="b1")

    async def test_existing_owner_needs_confirmation_unless_it_is_themselves(self):
        owner = {"id": "u", "name": "Ravi", "role": "business_owner", "business_ids": ["b0"]}
        with self.assertRaises(HTTPException) as caught:
            await self.check(owner)
        self.assertEqual(caught.exception.detail["code"], "OWNER_EMAIL_IN_USE")
        self.assertEqual(caught.exception.detail["businesses"], ["Dosa Hut"])
        await self.check(owner, confirmed=True)
        await self.check(owner, actor={"email": "A@x.com", "role": "business_owner"})

    async def test_managers_staff_and_taskoora_staff_are_never_made_owners(self):
        for role in ("manager", "staff", "support_admin", "platform_admin", "platform_operations"):
            with self.assertRaises(HTTPException) as caught:
                await self.check({"id": "u", "role": role, "business_ids": ["b0"]}, confirmed=True)
            self.assertEqual(caught.exception.detail["code"], "OWNER_EMAIL_NOT_ALLOWED", role)

    async def test_ensure_owner_never_changes_a_role(self):
        db = users_db({"id": "u", "role": "manager", "business_ids": ["b0"]})
        with patch_shared_multiple(db=db):
            with self.assertRaises(HTTPException):
                await server.ensure_business_owner_user("b2", "M", "a@x.com", "password123")
        db.users.update_one.assert_not_awaited()


class Razorpay:
    def __init__(self):
        self.cancelled = []

    def cancel_subscription(self, rz_id, at_cycle_end):
        self.cancelled.append((rz_id, at_cycle_end))
        return {}


async def run(fn, *args):
    return fn(*args)


class FairCancelTests(unittest.IsolatedAsyncioTestCase):
    async def cancel(self, sub, when="period_end"):
        self.db = SimpleNamespace(subscriptions=SimpleNamespace(find_one=AsyncMock(return_value=sub), update_one=AsyncMock()))
        self.push, self.razorpay = AsyncMock(), Razorpay()
        billing = saas_billing.SaasBilling(self.db, None, None, None, None, run, client=self.razorpay)
        with patch_shared_multiple(db=self.db, get_current_user=AsyncMock(return_value=ADMIN), validate_business_access=AsyncMock(),
                                   push_subscription_status_to_pos=self.push, record_subscription_event=AsyncMock(),
                                   create_audit_log=AsyncMock(), saas_billing_service=billing):
            return await server.cancel_subscription("s1", None, when=when)

    def paid(self, **extra):
        return {"id": "s1", "business_id": "b1", "status": "active", "current_period_end": FUTURE,
                "billing_provider": "razorpay", "billing_provider_id": "sub_paid", **extra}

    async def test_by_default_paid_time_is_kept_and_charging_stops_at_period_end(self):
        result = await self.cancel(self.paid())
        self.assertTrue(result["scheduled"])
        self.assertEqual(self.razorpay.cancelled, [("sub_paid", True)])
        self.push.assert_not_awaited()
        saved = self.db.subscriptions.update_one.await_args.args[1]["$set"]
        self.assertTrue(saved["cancel_at_period_end"])
        self.assertNotIn("status", saved)

    async def test_manual_payers_keep_paid_time_too(self):
        result = await self.cancel({"id": "s1", "business_id": "b1", "status": "active", "current_period_end": FUTURE})
        self.assertTrue(result["scheduled"])
        self.assertEqual(self.razorpay.cancelled, [])

    async def test_end_now_and_trials_end_immediately(self):
        for sub, when in ((self.paid(), "now"), ({"id": "s1", "business_id": "b1", "status": "trial", "trial_end": FUTURE}, "period_end")):
            result = await self.cancel(sub, when)
            self.assertFalse(result["scheduled"])
            self.push.assert_awaited_once()
            self.assertEqual(self.db.subscriptions.update_one.await_args.args[1]["$set"]["status"], "cancelled")


class ScheduledCancellationTests(unittest.IsolatedAsyncioTestCase):
    async def test_runs_even_with_automatic_expiry_off(self):
        now = datetime(2027, 1, 10, tzinfo=timezone.utc)
        due = {"id": "s1", "business_id": "b1", "status": "active", "cancel_at_period_end": True, "current_period_end": "2027-01-05T00:00:00+00:00"}
        found = []

        class Subs:
            def find(self, query, *_):
                found.append(query)
                return SimpleNamespace(to_list=AsyncMock(return_value=[due]))
            update_one = AsyncMock(return_value=SimpleNamespace(modified_count=1))

        db = SimpleNamespace(subscriptions=Subs())
        push = AsyncMock()
        outcome = await subscription_lifecycle.run_expiry(db, push, AsyncMock(), AsyncMock(), SimpleNamespace(warning=print), now=now,
                                                          environ={"SUBSCRIPTION_AUTO_EXPIRY": "off"})
        self.assertEqual((outcome["changed"], len(found)), (1, 1))
        push.assert_awaited_once_with("b1", "cancelled", due["current_period_end"])
        saved = Subs.update_one.await_args.args[1]["$set"]
        self.assertEqual((saved["status"], "cancelled_at" in saved), ("cancelled", True))


if __name__ == "__main__":
    unittest.main()

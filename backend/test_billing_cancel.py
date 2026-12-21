"""Ending a paid subscription must stop Razorpay, and a paid plan must keep its real limits in the POS."""
import os
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException

import saas_billing
from testing_support import patch_shared_multiple

with patch.dict(os.environ, {"MONGO_URL": "mongodb://127.0.0.1:27017", "DB_NAME": "admincore_billing_cancel_tests"}):
    import server

ADMIN = {"id": "root", "email": "root@x.com", "role": "platform_admin", "business_ids": []}
REFUSED = saas_billing.BillingError(400, "Razorpay: not cancellable", "RAZORPAY_ERROR")
UNREACHABLE = saas_billing.BillingError(502, "Could not reach Razorpay", "RAZORPAY_UNREACHABLE", retryable=True)


class Razorpay:
    def __init__(self, error=None, status="active"):
        self.error, self.status, self.cancelled = error, status, []

    def cancel_subscription(self, rz_id, at_cycle_end):
        if self.error:
            raise self.error
        self.cancelled.append((rz_id, at_cycle_end))
        return {}

    def get_subscription(self, rz_id):
        return {"id": rz_id, "status": self.status}


async def run(fn, *args):
    return fn(*args)


def paid(**extra):
    return {"id": "s1", "business_id": "b1", "status": "active", "plan_id": "p", "plan_slug": "starter",
            "billing_provider": "razorpay", "billing_provider_id": "sub_paid", **extra}


class StaffCancelTests(unittest.IsolatedAsyncioTestCase):
    async def cancel(self, sub, razorpay, via_edit=False):
        self.db = SimpleNamespace(subscriptions=SimpleNamespace(find_one=AsyncMock(return_value=sub), update_one=AsyncMock()))
        self.push = AsyncMock()
        billing = saas_billing.SaasBilling(self.db, None, None, None, None, run, client=razorpay)
        with patch_shared_multiple(db=self.db, get_current_user=AsyncMock(return_value=ADMIN), validate_business_access=AsyncMock(),
                                   push_subscription_status_to_pos=self.push, record_subscription_event=AsyncMock(),
                                   create_audit_log=AsyncMock(), saas_billing_service=billing):
            if via_edit:
                return await server.update_subscription("s1", server.SubscriptionUpdate(status="cancelled"), None)
            return await server.cancel_subscription("s1", None)

    async def test_both_ways_to_cancel_stop_the_payment_and_the_open_link(self):
        for via_edit in (False, True):
            razorpay = Razorpay()
            await self.cancel(paid(pending_checkout={"razorpay_subscription_id": "sub_link"}), razorpay, via_edit)
            self.assertEqual(razorpay.cancelled, [("sub_paid", False), ("sub_link", False)])
            self.push.assert_awaited_once()
            saved = self.db.subscriptions.update_one.await_args.args[1]["$set"]
            self.assertEqual((saved["status"], saved["pending_checkout"], saved["billing_provider_id"]), ("cancelled", None, None))

    async def test_nothing_changes_when_razorpay_does_not_confirm(self):
        for error in (UNREACHABLE, REFUSED):
            with self.assertRaises(HTTPException) as caught:
                await self.cancel(paid(), Razorpay(error))
            self.assertIn("nothing was changed", caught.exception.detail["message"])
            self.push.assert_not_awaited()
            self.db.subscriptions.update_one.assert_not_awaited()

    async def test_already_ended_in_razorpay_counts_as_stopped(self):
        await self.cancel(paid(), Razorpay(REFUSED, status="cancelled"))
        self.db.subscriptions.update_one.assert_awaited_once()

    async def test_businesses_without_automatic_payment_cancel_as_before(self):
        razorpay = Razorpay(UNREACHABLE)
        await self.cancel({"id": "s1", "business_id": "b1", "status": "trial"}, razorpay)
        self.db.subscriptions.update_one.assert_awaited_once()


class PlanChangeForPayingCustomerTests(unittest.IsolatedAsyncioTestCase):
    async def change(self, sub, **fields):
        db = SimpleNamespace(
            subscriptions=SimpleNamespace(find_one=AsyncMock(return_value=sub), update_one=AsyncMock()),
            plans=SimpleNamespace(find_one=AsyncMock(return_value={"id": fields.get("plan_id"), "slug": "pro"})),
            businesses=SimpleNamespace(update_one=AsyncMock()))
        self.push, self.save = AsyncMock(), db.subscriptions.update_one
        with patch_shared_multiple(db=db, get_current_user=AsyncMock(return_value=ADMIN), validate_business_access=AsyncMock(),
                                   push_admin_plan_to_pos=self.push, push_subscription_status_to_pos=AsyncMock(),
                                   record_subscription_event=AsyncMock(), create_audit_log=AsyncMock()):
            return await server.update_subscription("s1", server.SubscriptionUpdate(**fields), None)

    async def test_plan_and_billing_period_need_a_payment_link(self):
        for fields in ({"plan_id": "p-pro"}, {"billing_cycle": "yearly"}):
            with self.assertRaises(HTTPException) as caught:
                await self.change(paid(billing_cycle="monthly"), **fields)
            self.assertEqual((caught.exception.status_code, caught.exception.detail["code"]), (409, "PAYMENT_LINK_REQUIRED"))
            self.push.assert_not_awaited()
            self.save.assert_not_awaited()

    async def test_other_edits_still_work_with_the_same_plan_sent_along(self):
        await self.change(paid(billing_cycle="monthly"), plan_id="p", billing_cycle="monthly", status="suspended")
        self.save.assert_awaited_once()

    async def test_customers_without_automatic_payment_change_directly(self):
        for sub in ({"id": "s1", "business_id": "b1", "status": "active", "plan_id": "p"}, paid(status="cancelled")):
            await self.change(sub, plan_id="p-pro")
            self.push.assert_awaited_once()

    async def test_switching_a_cancelled_customer_on_by_hand_is_not_automatic_payment(self):
        await self.change(paid(status="cancelled"), status="active")
        self.assertIsNone(self.save.await_args.args[1]["$set"]["billing_provider_id"])


class PaidPlanLimitsTests(unittest.IsolatedAsyncioTestCase):
    async def push(self, plan, pos):
        db = SimpleNamespace(businesses=SimpleNamespace(
            find_one=AsyncMock(return_value={"id": "b1", "status": "active", "pos_external_id": "x", "pos_tenant_id": "t"}), update_one=AsyncMock()))
        with patch_shared_multiple(db=db, POS_CORE_API_BASE_URL="https://pos.example.com",
                                   pos_headers_for_admin_business=AsyncMock(return_value={}), pos_core_session_request=pos):
            try:
                await server.push_billing_state_to_pos("b1", "active", None, plan)
            except HTTPException:
                pass
        return db.businesses.update_one

    async def test_setting_a_plan_makes_the_full_limits_go_out_again(self):
        update = await self.push("starter", AsyncMock(return_value={}))
        self.assertEqual(update.await_args.args, ({"id": "b1"}, {"$unset": {"pos_entitlements_applied": ""}}))

    async def test_no_resend_without_a_plan_or_when_the_pos_refused(self):
        (await self.push(None, AsyncMock(return_value={}))).assert_not_awaited()
        (await self.push("starter", AsyncMock(side_effect=HTTPException(502, "down")))).assert_not_awaited()


if __name__ == "__main__":
    unittest.main()

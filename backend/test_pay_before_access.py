"""Pay before access: a new restaurant's POS stays closed until its first payment, and Rs 9 starts a trial."""
import logging
import os
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException

import access_policy
import subscription_lifecycle
from core.models import ManualPaymentCreate, SubscriptionCreate
from testing_support import patch_shared_multiple
from test_saas_billing import ENV, NOW as BILLING_NOW, Collection, FakeRazorpay, run_sync, signed
from test_trials_and_payments import ADMIN, FREE, PRO, fake_db

with patch.dict(os.environ, {"MONGO_URL": "mongodb://127.0.0.1:27017", "DB_NAME": "admincore_pay_first_tests"}):
    import server
import saas_billing

ON = {"PAYMENT_BEFORE_ACCESS": "true"}
ENTERPRISE = {"id": "p-ent", "slug": "business", "name": "Enterprise", "trial_days": 30, "pricing": {"monthly": 0, "yearly": 0}}


class PolicyTests(unittest.TestCase):
    def test_off_unless_switched_on(self):
        self.assertFalse(access_policy.enabled({}))
        self.assertTrue(access_policy.enabled({"PAYMENT_BEFORE_ACCESS": " TRUE "}))

    def test_what_must_be_paid_first(self):
        self.assertEqual(access_policy.awaiting_for(PRO, "trial", "monthly", {}), {"kind": "trial", "amount": 9, "billing_cycle": "monthly"})
        self.assertEqual(access_policy.awaiting_for(PRO, "active", "yearly", {}), {"kind": "paid", "amount": 29990, "billing_cycle": "yearly"})
        self.assertEqual(access_policy.awaiting_for(FREE, "active", "monthly", {})["kind"], "demo")
        self.assertIsNone(access_policy.awaiting_for(ENTERPRISE, "active", "monthly", {})["amount"], "no list price: the agreed price is paid")
        self.assertEqual(access_policy.awaiting_for(PRO, "trial", "monthly", {"TRIAL_ACCESS_FEE_RUPEES": "19"})["amount"], 19)
        self.assertEqual(access_policy.trial_fee({"TRIAL_ACCESS_FEE_RUPEES": "nonsense"}), 9)

    def test_the_pos_is_closed_while_waiting_for_payment(self):
        self.assertEqual(server.effective_pos_status("active", access_policy.PENDING), "suspended")
        self.assertIn(access_policy.PENDING, server.SUBSCRIPTION_STATUSES)


class EndpointTests(unittest.IsolatedAsyncioTestCase):
    async def call(self, fn, *args, db, linked=True):
        self.push_plan, self.event = AsyncMock(), AsyncMock()
        with patch.dict(os.environ, ON), patch_shared_multiple(
                db=db, get_current_user=AsyncMock(return_value=ADMIN), validate_business_access=AsyncMock(),
                push_admin_plan_to_pos=self.push_plan, business_linked_to_pos=AsyncMock(return_value=linked),
                record_subscription_event=self.event, create_audit_log=AsyncMock()):
            return await fn(*args, None)

    async def test_a_new_trial_waits_for_the_access_fee(self):
        db = fake_db(None)
        created = await self.call(server.create_subscription, SubscriptionCreate(business_id="b1", plan_id="p-pro", status="trial"), db=db)
        self.assertEqual(created["status"], "pending_payment")
        self.assertEqual(created["awaiting_payment"], {"kind": "trial", "amount": 9, "billing_cycle": "monthly"})
        self.assertIsNone(created["trial_end"]); self.assertIsNone(created["current_period_end"])
        self.push_plan.assert_awaited_once_with("b1", "pending_payment", None, "pro")
        self.assertEqual(self.event.await_args.args[1], "AWAITING_PAYMENT")

    async def test_a_new_paid_plan_waits_for_its_price(self):
        created = await self.call(server.create_subscription, SubscriptionCreate(business_id="b1", plan_id="p-pro", status="active", billing_cycle="yearly"), db=fake_db(None))
        self.assertEqual((created["status"], created["awaiting_payment"]["kind"], created["awaiting_payment"]["amount"]), ("pending_payment", "paid", 29990))

    async def test_without_the_rule_a_trial_starts_at_once(self):
        db = fake_db(None)
        with patch_shared_multiple(db=db, get_current_user=AsyncMock(return_value=ADMIN), validate_business_access=AsyncMock(),
                                   push_admin_plan_to_pos=AsyncMock(), business_linked_to_pos=AsyncMock(return_value=True),
                                   record_subscription_event=AsyncMock(), create_audit_log=AsyncMock()):
            created = await server.create_subscription(SubscriptionCreate(business_id="b1", plan_id="p-pro", status="trial"), None)
        self.assertEqual(created["status"], "trial"); self.assertIsNone(created["awaiting_payment"])

    async def test_a_state_saved_before_the_pos_account_existed_is_sent_again(self):
        db = fake_db(None)
        self.push_plan, linked = AsyncMock(), AsyncMock(side_effect=[False, True])
        with patch.dict(os.environ, ON), patch_shared_multiple(
                db=db, get_current_user=AsyncMock(return_value=ADMIN), validate_business_access=AsyncMock(), push_admin_plan_to_pos=self.push_plan,
                business_linked_to_pos=linked, record_subscription_event=AsyncMock(), create_audit_log=AsyncMock()):
            await server.create_subscription(SubscriptionCreate(business_id="b1", plan_id="p-pro", status="trial"), None)
        self.assertEqual(self.push_plan.await_count, 2)

    def waiting(self, kind="trial", plan="p-pro"):
        return {"id": "s1", "business_id": "b1", "status": "pending_payment", "plan_id": plan, "billing_cycle": "monthly",
                "awaiting_payment": {"kind": kind, "amount": 9, "billing_cycle": "monthly"}}

    async def test_nine_rupees_starts_the_trial(self):
        db = fake_db(self.waiting())
        result = await self.call(server.record_manual_payment, "s1", ManualPaymentCreate(amount=9, method="upi", reference="UTR9"), db=db)
        saved = db.subscriptions.update_one.await_args.args[1]["$set"]
        self.assertEqual(saved["status"], "trial"); self.assertIsNone(saved["awaiting_payment"])
        days = (datetime.fromisoformat(saved["trial_end"]) - datetime.fromisoformat(saved["trial_start"])).days
        self.assertEqual(days, 14)
        self.push_plan.assert_awaited_once_with("b1", "trial", saved["trial_end"], "pro")
        self.assertEqual((result["payment"]["purpose"], result["payment"]["amount"], result["payment"]["period_end"]), ("access_fee", 9.0, saved["trial_end"]))
        self.assertIn("TRIAL_STARTED", [call.args[1] for call in self.event.await_args_list])

    async def test_less_than_the_fee_opens_nothing(self):
        db = fake_db(self.waiting())
        with self.assertRaises(HTTPException) as caught:
            await self.call(server.record_manual_payment, "s1", ManualPaymentCreate(amount=5, method="upi"), db=db)
        self.assertEqual(caught.exception.status_code, 400)
        self.push_plan.assert_not_awaited(); db.billing_payments.insert_one.assert_not_awaited()

    async def test_a_free_demo_opens_after_the_fee(self):
        db = fake_db(self.waiting("demo", "p-free"), plan=FREE)
        await self.call(server.record_manual_payment, "s1", ManualPaymentCreate(amount=9, method="cash"), db=db)
        saved = db.subscriptions.update_one.await_args.args[1]["$set"]
        self.assertEqual((saved["status"], saved["trial_end"], saved["current_period_end"]), ("active", None, None))
        self.push_plan.assert_awaited_once_with("b1", "active", None, "free")

    async def test_paying_the_full_price_while_waiting_starts_the_paid_plan(self):
        sub = self.waiting(); sub["awaiting_payment"]["kind"] = "paid"
        db = fake_db(sub)
        result = await self.call(server.record_manual_payment, "s1", ManualPaymentCreate(amount=2999, method="upi"), db=db)
        saved = db.subscriptions.update_one.await_args.args[1]["$set"]
        self.assertEqual((saved["status"], saved["trial_end"], result["payment"]["purpose"]), ("active", None, "plan"))
        self.assertIsNone(saved["awaiting_payment"])

    async def test_a_trial_business_can_skip_the_trial_by_paying_the_plan(self):
        db = fake_db(self.waiting())
        result = await self.call(server.record_manual_payment, "s1", ManualPaymentCreate(amount=2999, method="upi", purpose="plan"), db=db)
        self.assertEqual((db.subscriptions.update_one.await_args.args[1]["$set"]["status"], result["payment"]["purpose"]), ("active", "plan"))


class ProvisioningTests(unittest.IsolatedAsyncioTestCase):
    async def run_with(self, sub, environ):
        db = SimpleNamespace(subscriptions=SimpleNamespace(find_one=AsyncMock(return_value=sub)))
        self.billing, self.tenant = AsyncMock(), AsyncMock()
        with patch.dict(os.environ, environ), patch_shared_multiple(db=db, push_billing_state_to_pos=self.billing, push_pos_tenant_state=self.tenant):
            await server.push_access_state_after_provisioning("b1")

    async def test_a_new_pos_account_is_closed_until_a_subscription_is_paid(self):
        await self.run_with(None, ON)
        self.tenant.assert_awaited_once_with("b1", "suspended")

    async def test_the_saved_subscription_is_sent_once_the_account_exists(self):
        await self.run_with({"status": "pending_payment", "plan_slug": "pro", "current_period_end": None}, ON)
        self.billing.assert_awaited_once_with("b1", "pending_payment", None, "pro")
        await self.run_with({"status": "trial", "plan_slug": "pro", "trial_end": "T", "current_period_end": "P"}, {})
        self.billing.assert_awaited_once_with("b1", "trial", "T", "pro")

    async def test_nothing_is_closed_when_the_rule_is_off(self):
        with patch.dict(os.environ, {"PAYMENT_BEFORE_ACCESS": "false"}):
            await self.run_with(None, {})
        self.tenant.assert_not_awaited(); self.billing.assert_not_awaited()


class OnlineTrialTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = SimpleNamespace(plans=Collection(), subscriptions=Collection(), businesses=Collection(),
                                  billing_events=Collection(unique="event_id"), billing_payments=Collection(unique="payment_id"))
        self.db.plans.rows = [{"id": "p-pro", "slug": "pro", "name": "Growth", "is_active": True, "trial_days": 14, "pricing": {"monthly": 2499, "yearly": 24990}}]
        self.db.businesses.rows = [{"id": "b1", "status": "active", "plan": "pro"}]
        self.db.subscriptions.rows = [{"id": "s1", "business_id": "b1", "status": "pending_payment", "plan_id": "p-pro", "plan_slug": "pro", "billing_cycle": "monthly",
                                       "awaiting_payment": {"kind": "trial", "amount": 9, "billing_cycle": "monthly"}}]
        self.razorpay, self.push = FakeRazorpay(), AsyncMock()
        self.billing = saas_billing.SaasBilling(self.db, self.push, AsyncMock(), AsyncMock(), logging.getLogger("t"), run_sync,
                                                client=self.razorpay, environ={**ENV, **ON}, now=lambda: BILLING_NOW)

    async def hook(self, event, rz_sub, n, payment=None, **fields):
        entity = {"id": rz_sub, "notes": {"admincore_subscription_id": "s1", "admincore_business_id": "b1"}, **fields}
        body = {"event": event, "created_at": 1000 + n, "payload": {"subscription": {"entity": entity}}}
        if payment:
            body["payload"]["payment"] = {"entity": payment}
        raw, signature = signed(body)
        return await self.billing.handle_webhook(raw, signature, f"evt_{n}", body)

    async def test_the_link_takes_nine_rupees_now_and_the_plan_price_when_the_trial_ends(self):
        result = await self.billing.start_checkout("b1", "pro", "monthly", {"id": "u", "email": "staff@x.com"})
        payload = self.razorpay.calls[-1][1]
        ends = BILLING_NOW + timedelta(days=14)
        self.assertEqual(payload["start_at"], int(ends.timestamp()))
        self.assertEqual(payload["addons"], [{"item": {"name": "Trial access", "amount": 900, "currency": "INR"}}])
        self.assertEqual(result["trial_end"], ends.isoformat())
        self.assertEqual(self.db.subscriptions.rows[0]["status"], "pending_payment", "a link alone opens nothing")
        self.push.assert_not_awaited()

    async def test_paying_the_link_starts_the_trial_and_the_first_charge_makes_it_active(self):
        link = await self.billing.start_checkout("b1", "pro", "monthly", {"id": "u", "email": "staff@x.com"})
        rz = link["razorpay_subscription_id"]
        start_at = int((BILLING_NOW + timedelta(days=14)).timestamp())
        self.assertEqual(await self.hook("subscription.authenticated", rz, 1, payment={"id": "pay_fee", "amount": 900, "status": "captured", "method": "upi"}, start_at=start_at), 200)
        sub = self.db.subscriptions.rows[0]
        self.assertEqual((sub["status"], sub["billing_provider_id"], sub["awaiting_payment"], sub["pending_checkout"]), ("trial", rz, None, None))
        self.assertEqual(sub["trial_end"], saas_billing.iso_from_unix(start_at))
        self.push.assert_awaited_once_with("b1", "trial", sub["trial_end"], "pro")
        fee = self.db.billing_payments.rows[0]
        self.assertEqual((fee["amount"], fee["purpose"]), (9.0, "access_fee"))
        self.assertEqual(await self.hook("subscription.charged", rz, 2, payment={"id": "pay_1", "amount": 249900, "status": "captured"},
                                         current_start=start_at, current_end=start_at + 30 * 86400), 200)
        sub = self.db.subscriptions.rows[0]
        self.assertEqual((sub["status"], sub["trial_end"]), ("active", None))

    async def test_a_normal_link_is_unchanged_and_an_unexpected_authentication_does_nothing(self):
        self.db.subscriptions.rows[0]["awaiting_payment"]["kind"] = "paid"
        link = await self.billing.start_checkout("b1", "pro", "monthly", {"id": "u", "email": "staff@x.com"})
        payload = self.razorpay.calls[-1][1]
        self.assertNotIn("start_at", payload); self.assertNotIn("addons", payload)
        await self.hook("subscription.authenticated", link["razorpay_subscription_id"], 1)
        self.assertEqual(self.db.subscriptions.rows[0]["status"], "pending_payment")
        await self.hook("subscription.activated", link["razorpay_subscription_id"], 2, current_start=1, current_end=2)
        sub = self.db.subscriptions.rows[0]
        self.assertEqual((sub["status"], sub["awaiting_payment"]), ("active", None))


class ExpiryTests(unittest.TestCase):
    def test_a_trial_that_pays_automatically_gets_two_days_for_its_first_charge(self):
        now = datetime(2027, 1, 10, tzinfo=timezone.utc)
        rules = subscription_lifecycle.expiry_rules("trials", now, 7)
        manual, autopay = rules[0][0], rules[1][0]
        self.assertIsNone(manual["billing_provider_id"])
        self.assertEqual(manual["trial_end"]["$lt"], now.isoformat())
        self.assertEqual(autopay["trial_end"]["$lt"], (now - timedelta(days=2)).isoformat())
        self.assertEqual(autopay["billing_provider_id"], {"$ne": None})


if __name__ == "__main__":
    unittest.main()

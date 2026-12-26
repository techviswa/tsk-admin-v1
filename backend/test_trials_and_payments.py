"""Trials get real end dates and can be extended; payments received outside Razorpay move the paid-until date."""
import os
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException

import subscription_dates as dates
from core.models import ManualPaymentCreate, TrialExtension, SubscriptionCreate, SubscriptionUpdate
from testing_support import patch_shared_multiple

with patch.dict(os.environ, {"MONGO_URL": "mongodb://127.0.0.1:27017", "DB_NAME": "admincore_trials_tests"}):
    import server

ADMIN = {"id": "root", "email": "root@x.com", "role": "platform_admin", "business_ids": []}
UTC = timezone.utc
NOW = datetime.now(UTC)
PRO = {"id": "p-pro", "slug": "pro", "name": "Pro", "trial_days": 14, "pricing": {"monthly": 2999, "yearly": 29990}}
FREE = {"id": "p-free", "slug": "free", "name": "Free", "trial_days": 0}


class DateRuleTests(unittest.TestCase):
    def test_calendar_months_clamp_to_the_last_day(self):
        self.assertEqual(dates.add_months(datetime(2027, 1, 31, tzinfo=UTC), 1), datetime(2027, 2, 28, tzinfo=UTC))
        self.assertEqual(dates.add_months(datetime(2026, 12, 26, tzinfo=UTC), 12), datetime(2027, 12, 26, tzinfo=UTC))

    def test_trials_never_end_instantly_and_free_never_lapses(self):
        self.assertEqual(dates.trial_days(FREE), 14)
        self.assertEqual(dates.trial_days({"trial_days": 30}), 30)
        self.assertIsNone(dates.first_period_end(FREE, "monthly", NOW))
        self.assertIsNotNone(dates.first_period_end(PRO, "yearly", NOW))

    def test_extension_counts_from_trial_end_or_today(self):
        later = NOW + timedelta(days=3)
        self.assertEqual(dates.extended_trial_end({"trial_end": later.isoformat()}, 7, NOW), (later + timedelta(days=7)).isoformat())
        self.assertEqual(dates.extended_trial_end({"trial_end": (NOW - timedelta(days=2)).isoformat()}, 7, NOW), (NOW + timedelta(days=7)).isoformat())

    def test_renewals_continue_from_the_current_end(self):
        end = datetime(2026, 12, 26, tzinfo=UTC)
        paid = datetime(2026, 12, 23, tzinfo=UTC)
        for status in ("active", "past_due"):
            start, finish = dates.paid_period({"status": status, "current_period_end": end.isoformat()}, "monthly", paid)
            self.assertEqual((start, finish), (end.isoformat(), datetime(2027, 1, 26, tzinfo=UTC).isoformat()), status)

    def test_trials_expired_and_plan_changes_start_on_the_payment_day(self):
        paid = datetime(2026, 12, 23, tzinfo=UTC)
        end = datetime(2027, 1, 23, tzinfo=UTC).isoformat()
        for sub, same in (({"status": "trial", "current_period_end": "2027-01-01T00:00:00+00:00"}, True),
                          ({"status": "expired", "current_period_end": "2026-11-01T00:00:00+00:00"}, True),
                          ({"status": "active", "current_period_end": "2027-01-01T00:00:00+00:00"}, False)):
            self.assertEqual(dates.paid_period(sub, "monthly", paid, same), (paid.isoformat(), end))

    def test_receipt_numbers_follow_the_indian_financial_year(self):
        self.assertEqual(dates.financial_year(datetime(2026, 12, 23, tzinfo=UTC)), "26-27")
        self.assertEqual(dates.financial_year(datetime(2027, 3, 31, 19, 0, tzinfo=UTC)), "27-28")  # 1 April in India
        self.assertEqual(dates.receipt_number("26-27", 7), "TSK/26-27/0007")

    def test_pos_sees_the_trial_end_during_a_trial(self):
        sub = {"trial_end": "T", "current_period_end": "P"}
        self.assertEqual((dates.pos_period_end("trial", sub), dates.pos_period_end("active", sub)), ("T", "P"))


def fake_db(sub=None, plan=PRO, existing_payment=None):
    return SimpleNamespace(
        subscriptions=SimpleNamespace(find_one=AsyncMock(side_effect=[sub, {**(sub or {}), "refreshed": True}]), update_one=AsyncMock(), insert_one=AsyncMock()),
        plans=SimpleNamespace(find_one=AsyncMock(return_value=plan)),
        businesses=SimpleNamespace(update_one=AsyncMock()),
        billing_payments=SimpleNamespace(find_one=AsyncMock(return_value=existing_payment), insert_one=AsyncMock()),
        counters=SimpleNamespace(find_one_and_update=AsyncMock(return_value={"seq": 3})),
    )


class EndpointTests(unittest.IsolatedAsyncioTestCase):
    async def call(self, fn, *args, db, **pushes):
        self.push_status, self.push_plan = AsyncMock(), AsyncMock()
        self.event = AsyncMock()
        with patch_shared_multiple(db=db, get_current_user=AsyncMock(return_value=ADMIN), validate_business_access=AsyncMock(),
                                   push_subscription_status_to_pos=self.push_status, push_admin_plan_to_pos=self.push_plan,
                                   business_linked_to_pos=AsyncMock(return_value=True),
                                   record_subscription_event=self.event, create_audit_log=AsyncMock()):
            return await fn(*args, None)

    async def test_extend_trial_tells_the_pos_then_saves(self):
        sub = {"id": "s1", "business_id": "b1", "status": "trial", "trial_end": (NOW + timedelta(days=2)).isoformat()}
        db = fake_db(sub)
        await self.call(server.extend_trial, "s1", TrialExtension(days=7, reason="asked nicely"), db=db)
        saved = db.subscriptions.update_one.await_args.args[1]["$set"]
        self.push_status.assert_awaited_once_with("b1", "trial", saved["trial_end"])
        self.assertEqual(saved["status"], "trial")
        self.assertEqual(self.event.await_args.args[1], "TRIAL_EXTENDED")

    async def test_paid_subscriptions_cannot_be_extended_as_trials(self):
        with self.assertRaises(HTTPException) as caught:
            await self.call(server.extend_trial, "s1", TrialExtension(days=7), db=fake_db({"id": "s1", "business_id": "b1", "status": "active"}))
        self.assertEqual(caught.exception.detail["code"], "NOT_A_TRIAL")

    async def test_recorded_payment_renews_from_the_current_end_with_a_receipt(self):
        end = (NOW + timedelta(days=3)).replace(microsecond=0)
        sub = {"id": "s1", "business_id": "b1", "status": "active", "plan_id": "p-pro", "billing_cycle": "monthly", "current_period_end": end.isoformat(), "cancel_at_period_end": True}
        db = fake_db(sub)
        result = await self.call(server.record_manual_payment, "s1", ManualPaymentCreate(amount=2999, method="UPI", reference="UTR123"), db=db)
        payment = result["payment"]
        self.assertEqual(payment["period_start"], end.isoformat())
        self.assertEqual(payment["receipt_number"], f"TSK/{dates.financial_year(NOW)}/0003")
        self.assertEqual((payment["method"], payment["source"], payment["reference"]), ("upi", "manual", "UTR123"))
        self.push_plan.assert_awaited_once_with("b1", "active", payment["period_end"], "pro")
        saved = db.subscriptions.update_one.await_args.args[1]["$set"]
        self.assertEqual((saved["status"], saved["current_period_end"], saved["cancel_at_period_end"]), ("active", payment["period_end"], False))

    async def test_nothing_is_saved_when_the_pos_refuses(self):
        sub = {"id": "s1", "business_id": "b1", "status": "trial", "plan_id": "p-pro", "billing_cycle": "monthly"}
        db = fake_db(sub)
        self.push_plan = AsyncMock(side_effect=HTTPException(502, "POS down"))
        with patch_shared_multiple(db=db, get_current_user=AsyncMock(return_value=ADMIN), validate_business_access=AsyncMock(),
                                   push_admin_plan_to_pos=self.push_plan):
            with self.assertRaises(HTTPException):
                await server.record_manual_payment("s1", ManualPaymentCreate(amount=999, method="cash"), None)
        db.billing_payments.insert_one.assert_not_awaited()
        db.counters.find_one_and_update.assert_not_awaited()
        # ...and the short "payment being saved" claim is released, so the retry is not told to wait.
        self.assertEqual(db.subscriptions.update_one.await_args.args[1], {"$unset": {"payment_in_progress_until": ""}})

    async def test_a_second_save_at_the_same_moment_records_nothing(self):
        sub = {"id": "s1", "business_id": "b1", "status": "active", "plan_id": "p-pro", "billing_cycle": "monthly",
               "current_period_end": (NOW + timedelta(days=3)).isoformat()}
        db = fake_db(sub)
        # The first save holds the claim, so this one's conditional update matches nothing.
        db.subscriptions.update_one = AsyncMock(return_value=SimpleNamespace(modified_count=0, matched_count=0))
        with self.assertRaises(HTTPException) as caught:
            await self.call(server.record_manual_payment, "s1", ManualPaymentCreate(amount=2999, method="cash"), db=db)
        self.assertEqual((caught.exception.status_code, caught.exception.detail["code"]), (409, "PAYMENT_IN_PROGRESS"))
        claim_filter = db.subscriptions.update_one.await_args.args[0]
        self.assertIn("payment_in_progress_until", str(claim_filter))
        self.push_plan.assert_not_awaited()
        db.billing_payments.insert_one.assert_not_awaited()

    async def test_refused_payments(self):
        base = {"id": "s1", "business_id": "b1", "status": "active", "plan_id": "p-pro", "billing_cycle": "monthly"}
        cases = [
            ({**base, "billing_provider": "razorpay", "billing_provider_id": "sub_x"}, PRO, None, ManualPaymentCreate(amount=1, method="upi"), 409),
            (base, PRO, None, ManualPaymentCreate(amount=1, method="crypto"), 400),
            (base, FREE, None, ManualPaymentCreate(amount=1, method="upi"), 400),
            (base, PRO, {"id": "old"}, ManualPaymentCreate(amount=1, method="upi", reference="UTR1"), 409),
            (base, PRO, None, ManualPaymentCreate(amount=1, method="upi", paid_on=(NOW + timedelta(days=5)).isoformat()), 400),
        ]
        for sub, plan, existing, body, status in cases:
            with self.assertRaises(HTTPException) as caught:
                await self.call(server.record_manual_payment, "s1", body, db=fake_db(sub, plan, existing))
            self.assertEqual(caught.exception.status_code, status, body)

    async def test_typed_in_renewal_dates_reach_the_pos(self):
        sub = {"id": "s1", "business_id": "b1", "status": "active", "current_period_end": "2026-12-26T00:00:00+00:00"}
        db = fake_db(sub)
        await self.call(server.update_subscription, "s1", SubscriptionUpdate(current_period_end="2027-01-26"), db=db)
        self.push_status.assert_awaited_once_with("b1", "active", "2027-01-26T00:00:00+00:00")

    async def test_new_trial_tells_the_pos_its_end_date(self):
        db = fake_db()
        db.subscriptions.find_one = AsyncMock(side_effect=[None, {"id": "x"}])
        with patch_shared_multiple(db=db, get_current_user=AsyncMock(return_value=ADMIN), validate_business_access=AsyncMock(),
                                   push_admin_plan_to_pos=(push := AsyncMock()), business_linked_to_pos=AsyncMock(return_value=True),
                                   record_subscription_event=AsyncMock(), create_audit_log=AsyncMock()):
            await server.create_subscription(SubscriptionCreate(business_id="b1", plan_id="p-pro", status="trial"), None)
        doc = db.subscriptions.insert_one.await_args.args[0]
        push.assert_awaited_once_with("b1", "trial", doc["trial_end"], "pro")
        self.assertAlmostEqual((dates.parse(doc["trial_end"]) - NOW).days, 13, delta=1)


if __name__ == "__main__":
    unittest.main()


class RecurringRevenueTests(unittest.TestCase):
    def test_trials_are_not_revenue_and_yearly_counts_monthly(self):
        from routes.control_center import monthly_recurring_revenue
        plans = {"p": {"pricing": {"monthly": 999, "yearly": 9990}}}
        subs = [{"status": "active", "plan_id": "p", "billing_cycle": "monthly"},
                {"status": "active", "plan_id": "p", "billing_cycle": "yearly"},
                {"status": "trial", "plan_id": "p", "billing_cycle": "monthly"}]
        self.assertAlmostEqual(monthly_recurring_revenue(subs, plans), 999 + 832.5)

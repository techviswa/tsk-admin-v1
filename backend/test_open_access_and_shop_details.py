"""Staff can open a restaurant's POS without a payment, and shop details reach the POS."""
import os
import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException

import shop_details
from core.models import FreeAccessGrant, ShopDetails
from testing_support import patch_shared_multiple
from test_trials_and_payments import ADMIN, FREE, PRO, fake_db

with patch.dict(os.environ, {"MONGO_URL": "mongodb://127.0.0.1:27017", "DB_NAME": "admincore_open_access_tests"}):
    import server

OWNER = {"id": "o1", "email": "owner@x.com", "role": "business_owner", "business_ids": ["b1"], "platform_permissions": []}


def waiting(kind="trial", plan="p-pro", status="pending_payment"):
    return {"id": "s1", "business_id": "b1", "status": status, "plan_id": plan, "billing_cycle": "monthly",
            "awaiting_payment": {"kind": kind, "amount": 9, "billing_cycle": "monthly"}}


class FreeAccessTests(unittest.IsolatedAsyncioTestCase):
    async def call(self, data, *, db, user=ADMIN):
        self.push_plan, self.event, self.audit = AsyncMock(), AsyncMock(), AsyncMock()
        with patch_shared_multiple(db=db, get_current_user=AsyncMock(return_value=user), validate_business_access=AsyncMock(),
                                   push_admin_plan_to_pos=self.push_plan, record_subscription_event=self.event, create_audit_log=self.audit):
            return await server.grant_free_access("s1", data, None)

    async def test_a_free_trial_opens_the_pos_for_the_days_given(self):
        db = fake_db(waiting())
        await self.call(FreeAccessGrant(kind="trial", days=10, reason="Friend of the founder"), db=db)
        saved = db.subscriptions.update_one.await_args.args[1]["$set"]
        self.assertEqual(saved["status"], "trial"); self.assertIsNone(saved["awaiting_payment"])
        self.assertEqual((datetime.fromisoformat(saved["trial_end"]) - datetime.fromisoformat(saved["trial_start"])).days, 10)
        self.push_plan.assert_awaited_once_with("b1", "trial", saved["trial_end"], "pro")
        self.assertEqual(saved["free_access"]["reason"], "Friend of the founder")
        self.assertEqual(saved["free_access"]["granted_by"]["email"], "root@x.com")
        self.assertEqual(self.event.await_args.args[1], "FREE_ACCESS_GRANTED")
        self.assertEqual(self.audit.await_args.args[3], "free_access_granted")

    async def test_the_plan_itself_can_be_given_free_until_a_date(self):
        db = fake_db(waiting("paid"))
        await self.call(FreeAccessGrant(kind="complimentary", days=30, reason="Launch partner"), db=db)
        saved = db.subscriptions.update_one.await_args.args[1]["$set"]
        self.assertEqual((saved["status"], saved["trial_end"]), ("active", None))
        self.assertEqual((datetime.fromisoformat(saved["current_period_end"]) - datetime.fromisoformat(saved["current_period_start"])).days, 30)
        self.push_plan.assert_awaited_once_with("b1", "active", saved["current_period_end"], "pro")

    async def test_a_free_demo_opens_with_no_end_date(self):
        db = fake_db(waiting("demo", "p-free"), plan=FREE)
        await self.call(FreeAccessGrant(kind="trial", days=14, reason="Demo for a lead"), db=db)
        saved = db.subscriptions.update_one.await_args.args[1]["$set"]
        self.assertEqual((saved["status"], saved["trial_end"], saved["current_period_end"]), ("active", None, None))
        self.push_plan.assert_awaited_once_with("b1", "active", None, "free")

    async def test_an_expired_business_can_be_reopened_free(self):
        db = fake_db(waiting(status="expired"))
        await self.call(FreeAccessGrant(kind="complimentary", days=7, reason="Goodwill week"), db=db)
        self.assertEqual(db.subscriptions.update_one.await_args.args[1]["$set"]["status"], "active")

    async def test_a_business_that_already_has_access_is_left_alone(self):
        db = fake_db(waiting(status="active"))
        with self.assertRaises(HTTPException) as caught:
            await self.call(FreeAccessGrant(kind="trial", days=7, reason="Should not apply"), db=db)
        self.assertEqual(caught.exception.status_code, 409)
        self.push_plan.assert_not_awaited(); db.subscriptions.update_one.assert_not_awaited()

    async def test_nothing_is_saved_when_the_pos_refuses(self):
        db = fake_db(waiting())
        self.push_plan = AsyncMock(side_effect=HTTPException(status_code=502, detail="POS down"))
        with patch_shared_multiple(db=db, get_current_user=AsyncMock(return_value=ADMIN), validate_business_access=AsyncMock(),
                                   push_admin_plan_to_pos=self.push_plan, record_subscription_event=AsyncMock(), create_audit_log=AsyncMock()):
            with self.assertRaises(HTTPException):
                await server.grant_free_access("s1", FreeAccessGrant(kind="trial", days=7, reason="POS is down"), None)
        db.subscriptions.update_one.assert_not_awaited()

    async def test_a_restaurant_owner_cannot_give_themselves_free_access(self):
        db = fake_db(waiting())
        with self.assertRaises(HTTPException) as caught:
            await self.call(FreeAccessGrant(kind="trial", days=7, reason="I would like it free"), db=db, user=OWNER)
        self.assertEqual(caught.exception.status_code, 403)
        self.push_plan.assert_not_awaited(); db.subscriptions.update_one.assert_not_awaited()

    def test_a_reason_and_sensible_days_are_required(self):
        for bad in ({"kind": "trial", "days": 7, "reason": "no"}, {"kind": "trial", "days": 0, "reason": "long enough"},
                    {"kind": "trial", "days": 400, "reason": "long enough"}):
            with self.assertRaises(ValueError):
                FreeAccessGrant(**bad)

    async def test_an_unknown_kind_is_refused(self):
        with self.assertRaises(HTTPException) as caught:
            await self.call(FreeAccessGrant(kind="forever", days=7, reason="long enough"), db=fake_db(waiting()))
        self.assertEqual(caught.exception.status_code, 400)


class ShopDetailsRules(unittest.TestCase):
    def test_details_become_the_pos_field_names(self):
        self.assertEqual(shop_details.clean({"phone": " 98765 43210 ", "address": "1 Main Rd", "gst": "36abcde1234f1z5", "fssai": "1234 5678 9012 34",
                                             "legal_name": "Iru Uru Foods"}),
                         {"phone": "98765 43210", "address": "1 Main Rd", "legalName": "Iru Uru Foods", "gst": "36ABCDE1234F1Z5",
                          "gstScheme": "regular", "fssai": "12345678901234"})

    def test_empty_fields_are_left_out(self):
        self.assertEqual(shop_details.clean({"phone": "", "address": None, "gst": "  "}), {})
        self.assertEqual(shop_details.clean(None), {})

    def test_wrong_values_get_a_plain_message(self):
        for bad in ({"gst": "123"}, {"fssai": "12345"}, {"gst_scheme": "maybe"}, {"phone": "12"},
                    {"gst": "36ABCDE1234F1Z5", "gst_scheme": "unregistered"}):
            with self.assertRaises(ValueError, msg=str(bad)):
                shop_details.clean(bad)

    def test_not_registered_is_kept_without_a_gstin(self):
        self.assertEqual(shop_details.clean({"gst_scheme": "unregistered"}), {"gstScheme": "unregistered"})


class ShopDetailsEndpointTests(unittest.IsolatedAsyncioTestCase):
    BUSINESS = {"id": "b1", "pos_external_id": "ext-1", "pos_tenant_id": "admincore-b1"}

    async def test_details_are_saved_in_the_pos_with_its_current_version(self):
        db = SimpleNamespace(businesses=SimpleNamespace(update_one=AsyncMock()))
        returned = {"shopName": "Iru Uru", "phone": "9876543210", "updated_at": "V2", "secret_extra": "x"}
        pos = AsyncMock(side_effect=[{"data": {"updated_at": "V1"}}, {"data": returned}])
        with patch_shared_multiple(db=db, get_current_user=AsyncMock(return_value=ADMIN), require_business_admin_scope=AsyncMock(return_value=self.BUSINESS),
                                   business_linked_to_pos=AsyncMock(return_value=True), pos_core_session_request=pos,
                                   pos_headers_for_admin_business=AsyncMock(return_value={"x-tenant-id": "admincore-b1"}), create_audit_log=AsyncMock()):
            result = await server.update_shop_details("b1", ShopDetails(phone="9876543210"), None)
        self.assertEqual(pos.await_args_list[0].args[:2], ("GET", "admincore/business-profile/ext-1"))
        put = pos.await_args_list[1]
        self.assertEqual(put.args[:2], ("PUT", "admincore/business-profile/ext-1"))
        self.assertEqual(put.kwargs["json"], {"tenant_id": "admincore-b1", "expected_updated_at": "V1", "phone": "9876543210"})
        self.assertEqual(result["saved"], "pos"); self.assertNotIn("secret_extra", result["pos_profile"])
        saved = db.businesses.update_one.await_args.args[1]
        self.assertEqual(saved["$set"]["pos_source_updated_at"], "V2"); self.assertIn("pending_shop_details", saved["$unset"])

    async def test_details_wait_when_the_pos_account_is_not_ready(self):
        db = SimpleNamespace(businesses=SimpleNamespace(update_one=AsyncMock()))
        pos = AsyncMock()
        with patch_shared_multiple(db=db, get_current_user=AsyncMock(return_value=ADMIN), require_business_admin_scope=AsyncMock(return_value={"id": "b1"}),
                                   business_linked_to_pos=AsyncMock(return_value=False), pos_core_session_request=pos):
            result = await server.update_shop_details("b1", ShopDetails(phone="9876543210", address="1 Main Rd"), None)
        self.assertEqual(result["saved"], "pending"); pos.assert_not_awaited()
        self.assertEqual(db.businesses.update_one.await_args.args[1]["$set"]["pending_shop_details"], {"phone": "9876543210", "address": "1 Main Rd"})

    async def test_a_bad_gstin_is_refused_before_anything_is_sent(self):
        pos = AsyncMock()
        with patch_shared_multiple(db=SimpleNamespace(), get_current_user=AsyncMock(return_value=ADMIN), require_business_admin_scope=AsyncMock(return_value=self.BUSINESS),
                                   pos_core_session_request=pos):
            with self.assertRaises(HTTPException) as caught:
                await server.update_shop_details("b1", ShopDetails(gst="NOTAGSTIN"), None)
        self.assertEqual(caught.exception.status_code, 400); pos.assert_not_awaited()

    async def test_waiting_details_are_sent_once_the_pos_account_exists(self):
        business = {**self.BUSINESS, "pending_shop_details": {"phone": "9876543210"}}
        db = SimpleNamespace(businesses=SimpleNamespace(find_one=AsyncMock(return_value=business), update_one=AsyncMock()))
        send = AsyncMock()
        with patch_shared_multiple(db=db, business_linked_to_pos=AsyncMock(return_value=True), send_shop_details_to_pos=send):
            await server.apply_pending_shop_details("b1")
        send.assert_awaited_once_with(business, {"phone": "9876543210"})

    async def test_a_pos_refusal_does_not_undo_the_new_account(self):
        business = {**self.BUSINESS, "pending_shop_details": {"phone": "9876543210"}}
        db = SimpleNamespace(businesses=SimpleNamespace(find_one=AsyncMock(return_value=business), update_one=AsyncMock()))
        with patch_shared_multiple(db=db, business_linked_to_pos=AsyncMock(return_value=True),
                                   send_shop_details_to_pos=AsyncMock(side_effect=HTTPException(status_code=400, detail="bad"))):
            await server.apply_pending_shop_details("b1")
        self.assertIn("shop_details_error", db.businesses.update_one.await_args.args[1]["$set"])


class FakeCollection:
    """Enough of a collection for the delete: it remembers what was removed."""
    def __init__(self, rows=None):
        self.rows = list(rows or [])
        self.insert_one = AsyncMock(); self.update_one = AsyncMock(); self.delete_one = AsyncMock()

    async def delete_many(self, query):
        key, value = next(iter(query.items())) if "$or" not in query else ("business_id", None)
        before = len(self.rows)
        if value is not None:
            self.rows = [row for row in self.rows if row.get(key) != value]
        return SimpleNamespace(deleted_count=before - len(self.rows))

    async def find_one(self, *args, **kwargs):
        return self.rows[0] if self.rows else None

    def find(self, *args, **kwargs):
        return SimpleNamespace(to_list=AsyncMock(return_value=list(self.rows)))


class FakeDb:
    def __init__(self, **collections):
        self.collections = collections

    def __getattr__(self, name):
        return self.collections.setdefault(name, FakeCollection())

    def __getitem__(self, name):
        return getattr(self, name)

    async def list_collection_names(self):
        return list(self.collections)


class DeleteLinkedBusinessTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.business = {"id": "b1", "name": "Iru Uru", "slug": "iru-uru", "pos_external_id": "ext-1", "pos_tenant_id": "admincore-b1"}
        self.db = FakeDb(
            businesses=FakeCollection([self.business]),
            subscriptions=FakeCollection([{"id": "s1", "business_id": "b1", "status": "pending_payment"}]),
            outlets=FakeCollection([{"business_id": "b1"}, {"business_id": "other"}]),
            products=FakeCollection([{"business_id": "b1"}]),
            billing_payments=FakeCollection([{"business_id": "b1", "amount": 9}]),
            audit_logs=FakeCollection([{"business_id": "b1"}]),
            users=FakeCollection([{"id": "owner", "role": "business_owner", "business_ids": ["b1"]},
                                  {"id": "shared", "role": "business_owner", "business_ids": ["b1", "b2"]}]),
            user_mfa=FakeCollection(), pos_profile_jobs=FakeCollection(), deleted_businesses=FakeCollection())
        self.push, self.audit = AsyncMock(), AsyncMock()

    async def delete(self, name="iru uru ", reason="Added by mistake", user=ADMIN):
        with patch_shared_multiple(db=self.db, get_current_user=AsyncMock(return_value=user), push_pos_tenant_state=self.push, create_audit_log=self.audit):
            return await server.delete_business("b1", None, confirm_name=name, reason=reason)

    async def test_the_pos_is_closed_first_then_the_restaurant_is_removed(self):
        result = await self.delete()
        self.push.assert_awaited_once_with("b1", "cancelled")
        self.assertEqual(self.db.outlets.rows, [{"business_id": "other"}], "other restaurants are untouched")
        self.assertEqual(self.db.products.rows, []); self.assertEqual(self.db.subscriptions.rows, [])
        self.db.businesses.delete_one.assert_awaited_once_with({"id": "b1"})
        saved = self.db.deleted_businesses.insert_one.await_args.args[0]
        self.assertEqual((saved["pos_tenant_id"], saved["reason"], saved["pos_purged"]), ("admincore-b1", "Added by mistake", False))
        self.assertEqual(result["removed_logins"], 1)

    async def test_payments_received_and_the_activity_log_are_kept(self):
        await self.delete()
        self.assertEqual(len(self.db.billing_payments.rows), 1); self.assertEqual(len(self.db.audit_logs.rows), 1)

    async def test_a_login_used_only_here_is_removed_and_a_shared_one_is_kept(self):
        await self.delete()
        self.db.users.delete_one.assert_awaited_once_with({"id": "owner"})
        kept = self.db.users.update_one.await_args
        self.assertEqual(kept.args[0], {"id": "shared"}); self.assertEqual(kept.args[1]["$set"]["business_ids"], ["b2"])

    async def test_the_name_must_be_typed_and_a_reason_given(self):
        for name, reason in (("wrong name", "Added by mistake"), ("Iru Uru", "no"), (None, None)):
            with self.assertRaises(HTTPException) as caught:
                await self.delete(name, reason)
            self.assertEqual(caught.exception.status_code, 400)
        self.push.assert_not_awaited(); self.db.businesses.delete_one.assert_not_awaited()

    async def test_nothing_is_removed_when_the_pos_does_not_close_the_account(self):
        self.push.side_effect = HTTPException(status_code=502, detail="POS down")
        with self.assertRaises(HTTPException):
            await self.delete()
        self.assertEqual(len(self.db.outlets.rows), 2); self.db.businesses.delete_one.assert_not_awaited()
        self.db.deleted_businesses.insert_one.assert_not_awaited()

    async def test_a_restaurant_on_automatic_payment_must_be_cancelled_first(self):
        self.db.subscriptions.rows[0].update({"status": "active", "billing_provider_id": "sub_X", "billing_provider": "razorpay"})
        with patch.object(server.saas_billing, "pays_automatically", return_value=True):
            with self.assertRaises(HTTPException) as caught:
                await self.delete()
        self.assertEqual(caught.exception.status_code, 409); self.push.assert_not_awaited()

    async def test_only_a_platform_admin_can_delete(self):
        with self.assertRaises(HTTPException) as caught:
            await self.delete(user=OWNER)
        self.assertEqual(caught.exception.status_code, 403); self.push.assert_not_awaited()


class WaitingForPaymentEntitlementTests(unittest.IsolatedAsyncioTestCase):
    async def features(self, status):
        import core.entitlements as entitlements
        sub = {"id": "s1", "business_id": "b1", "status": status, "plan_id": "p-pro"}
        plan = {"id": "p-pro", "slug": "pro", "name": "Growth", "features": {"users.manage": True}}
        empty = SimpleNamespace(find=lambda *a, **k: SimpleNamespace(to_list=AsyncMock(return_value=[])), find_one=AsyncMock(return_value=None))
        db = SimpleNamespace(plan_entitlements=empty, plan_limits=empty, business_addons=empty, addon_entitlements=empty,
                             business_entitlement_overrides=empty, business_limit_overrides=empty, business_modules=empty, businesses=empty)
        self.entitlements = entitlements
        with patch_shared_multiple(db=db), patch.object(entitlements, "get_business_plan", AsyncMock(return_value=(sub, plan))):
            try:
                await entitlements.require_feature("b1", "users.manage")
                return "allowed"
            except HTTPException as exc:
                return exc.detail["code"]

    async def test_a_restaurant_waiting_for_payment_can_still_be_set_up(self):
        self.assertEqual(await self.features("pending_payment"), "allowed")

    async def test_an_ended_plan_is_named_as_such_not_as_a_small_plan(self):
        self.assertEqual(await self.features("expired"), "SUBSCRIPTION_INACTIVE")


if __name__ == "__main__":
    unittest.main()

"""Business Control: overrides can be listed and removed with a reason, add-ons cancelled, and the
POS's live state compared with what AdminCore grants — without failing when the POS is unreachable."""
import os
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

with patch.dict(os.environ, {"MONGO_URL": "mongodb://127.0.0.1:27017", "DB_NAME": "admincore_business_control_tests"}):
    import server

REQUEST = SimpleNamespace(cookies={}, headers={})
ADMIN = {"id": "root", "email": "root@x.com", "role": "platform_admin", "business_ids": []}
AUDITOR = {"id": "aud", "email": "aud@x.com", "role": "platform_auditor", "business_ids": []}
BUSINESS = {"id": "b1", "name": "Cafe", "status": "active", "plan": "business",
            "pos_external_id": "pos-b1", "pos_tenant_id": "pos-t1",
            "pos_entitlements_applied": {"plan": "enterprise", "enabled_features": ["billing"], "limits": {}}}
ENTITLEMENTS = {"subscription_active": True, "subscription": {"status": "active"},
                "plan": {"id": "p", "name": "Business", "slug": "business", "pricing": {"monthly": 0}},
                "features": {"pos.basic": True}, "limits": {}, "sources": {"plan": ["pos.basic"], "addons": [], "overrides": []},
                "module_overrides": {}}


class Base(unittest.IsolatedAsyncioTestCase):
    def common(self, user=ADMIN, db=None):
        managers = [
            patch.object(server, "get_current_user", new_callable=AsyncMock, return_value=user),
            patch.object(server, "validate_business_access", new_callable=AsyncMock, return_value=BUSINESS),
            patch.object(server, "record_subscription_event", new_callable=AsyncMock),
            patch.object(server, "create_audit_log", new_callable=AsyncMock),
        ]
        if db is not None:
            managers.append(patch.object(server, "db", db))
        for manager in managers:
            manager.start()
            self.addCleanup(manager.stop)
        return managers


class OverrideTests(Base):
    async def test_removing_an_override_needs_a_reason_and_is_audited(self):
        coll = SimpleNamespace(find_one_and_delete=AsyncMock(return_value={"feature_code": "kot.basic", "enabled": True}))
        self.common(db=SimpleNamespace(business_entitlement_overrides=coll))
        with self.assertRaises(server.HTTPException) as raised:
            await server.delete_entitlement_override("b1", "kot.basic", server.ReasonBody(reason=""), REQUEST)
        self.assertEqual(raised.exception.status_code, 400)
        coll.find_one_and_delete.assert_not_awaited()
        await server.delete_entitlement_override("b1", "kot.basic", server.ReasonBody(reason="Trial ended"), REQUEST)
        coll.find_one_and_delete.assert_awaited_once_with({"business_id": "b1", "feature_code": "kot.basic"}, {"_id": 0})
        server.create_audit_log.assert_awaited_once()

    async def test_removing_a_missing_limit_override_is_404(self):
        coll = SimpleNamespace(find_one_and_delete=AsyncMock(return_value=None))
        self.common(db=SimpleNamespace(business_limit_overrides=coll))
        with self.assertRaises(server.HTTPException) as raised:
            await server.delete_limit_override("b1", "outlets.max", server.ReasonBody(reason="cleanup"), REQUEST)
        self.assertEqual(raised.exception.status_code, 404)

    async def test_auditor_cannot_remove_overrides(self):
        coll = SimpleNamespace(find_one_and_delete=AsyncMock())
        self.common(user=AUDITOR, db=SimpleNamespace(business_entitlement_overrides=coll))
        with self.assertRaises(server.HTTPException) as raised:
            await server.delete_entitlement_override("b1", "kot.basic", server.ReasonBody(reason="Trial ended"), REQUEST)
        self.assertEqual(raised.exception.status_code, 403)
        coll.find_one_and_delete.assert_not_awaited()


class AddonTests(Base):
    def addon_db(self, status="active"):
        return SimpleNamespace(business_addons=SimpleNamespace(
            find_one=AsyncMock(return_value={"id": "g1", "business_id": "b1", "addon_code": "extra_outlet", "status": status}),
            update_one=AsyncMock()))

    async def test_cancel_keeps_the_grant_and_records_why(self):
        db = self.addon_db()
        self.common(db=db)
        result = await server.update_business_addon("g1", server.AddonStatusUpdate(status="cancelled", reason="Customer request"), REQUEST)
        self.assertEqual(result["status"], "cancelled")
        update = db.business_addons.update_one.await_args.args
        self.assertEqual(update[0], {"id": "g1"})
        self.assertEqual(update[1]["$set"]["status"], "cancelled")
        server.create_audit_log.assert_awaited_once()

    async def test_unknown_status_and_missing_reason_are_refused(self):
        db = self.addon_db()
        self.common(db=db)
        for body in (server.AddonStatusUpdate(status="deleted", reason="whatever"),
                     server.AddonStatusUpdate(status="cancelled", reason="")):
            with self.assertRaises(server.HTTPException) as raised:
                await server.update_business_addon("g1", body, REQUEST)
            self.assertEqual(raised.exception.status_code, 400)
        db.business_addons.update_one.assert_not_awaited()


class PosControlTests(Base):
    def control_db(self):
        return SimpleNamespace(
            pos_change_jobs=SimpleNamespace(find_one=AsyncMock(return_value={"status": "synced"})),
            business_addons=SimpleNamespace(find=lambda *a, **k: SimpleNamespace(
                sort=lambda *a, **k: SimpleNamespace(to_list=AsyncMock(return_value=[]))))
        )

    async def run_control(self, pos_reply):
        self.common(db=self.control_db())
        with patch.object(server, "get_business_entitlements", new_callable=AsyncMock, return_value=ENTITLEMENTS), \
             patch.object(server, "POS_CORE_API_BASE_URL", "https://pos.example.com"), \
             patch.object(server, "pos_headers_for_admin_business", new_callable=AsyncMock, return_value={}), \
             patch.object(server, "pos_core_session_request", pos_reply):
            return await server.business_pos_control("b1", REQUEST)

    async def test_reports_in_sync_when_the_pos_matches(self):
        desired = server.pos_entitlement_payload(ENTITLEMENTS)
        pos = AsyncMock(return_value={"data": {"plan": {"key": desired["plan"], "name": "Enterprise"},
                                               "enabled_features": desired["enabled_features"], "usage": {"staff": 2}}})
        result = await self.run_control(pos)
        self.assertTrue(result["live"]["available"])
        self.assertIs(result["in_sync"], True)
        self.assertEqual(result["live"]["usage"], {"staff": 2})
        self.assertEqual(pos.await_args.args, ("GET", "admincore/tenants/pos-b1"))

    async def test_reports_drift_when_the_pos_differs(self):
        pos = AsyncMock(return_value={"data": {"plan": {"key": "starter"}, "enabled_features": []}})
        result = await self.run_control(pos)
        self.assertIs(result["in_sync"], False)

    async def test_unreachable_pos_is_reported_not_raised(self):
        pos = AsyncMock(side_effect=server.HTTPException(status_code=502, detail="down"))
        result = await self.run_control(pos)
        self.assertFalse(result["live"]["available"])
        self.assertIsNone(result["in_sync"])
        self.assertEqual(result["desired"]["plan"], "enterprise")

    async def test_business_owner_cannot_open_control(self):
        owner = {"id": "o", "email": "o@x.com", "role": "business_owner", "business_ids": ["b1"]}
        self.common(user=owner, db=self.control_db())
        with self.assertRaises(server.HTTPException) as raised:
            await server.business_pos_control("b1", REQUEST)
        self.assertEqual(raised.exception.status_code, 403)


class FeatureSwitchTests(Base):
    def pos(self, capabilities, reply=None):
        async def fake(method, endpoint, json=None, params=None, **kwargs):
            if endpoint == "admincore/capabilities":
                return {"data": capabilities}
            fake.calls.append((method, endpoint, json, params))
            return reply or {"data": {"business": [], "outlets": [], "changed": []}}
        fake.calls = []
        return fake

    def patches(self, fake):
        for manager in (patch.object(server, "POS_CORE_API_BASE_URL", "https://pos.example.com"),
                        patch.object(server, "pos_headers_for_admin_business", new_callable=AsyncMock, return_value={}),
                        patch.object(server, "pos_core_session_request", fake)):
            manager.start()
            self.addCleanup(manager.stop)

    async def test_old_pos_is_reported_as_not_ready(self):
        self.common()
        fake = self.pos({"product_commands": 1})
        self.patches(fake)
        result = await server.read_business_pos_features("b1", REQUEST)
        self.assertFalse(result["available"])
        self.assertEqual(result["code"], "POS_FEATURE_CONTROL_UNSUPPORTED")
        self.assertEqual(fake.calls, [])

    async def test_change_sends_reason_actor_and_never_outside_plan(self):
        self.common()
        fake = self.pos({"feature_control": 1}, {"data": {"changed": [{"feature_key": "kot"}]}})
        self.patches(fake)
        body = server.PosFeatureChange(business={"kot": False}, outlets={"o1": {"kot": True}, "o2": {}}, reason="Kitchen refit")
        result = await server.change_business_pos_features("b1", body, REQUEST)
        method, endpoint, payload, _ = fake.calls[0]
        self.assertEqual((method, endpoint), ("PUT", "admincore/tenants/pos-b1/features"))
        self.assertEqual(payload["tenant_id"], "pos-t1")
        self.assertIs(payload["allow_outside_plan"], False)
        self.assertEqual(payload["outlets"], {"o1": {"kot": True}})
        self.assertEqual(payload["actor"]["id"], "root")
        self.assertRegex(payload["request_id"], r"^[a-zA-Z0-9_-]{8,100}$")
        self.assertEqual(result["changed"], [{"feature_key": "kot"}])
        server.create_audit_log.assert_awaited_once()

    async def test_a_stale_version_is_reported_as_a_conflict_not_a_pos_failure(self):
        self.common()
        async def fake(method, endpoint, json=None, params=None, **kwargs):
            if endpoint == "admincore/capabilities":
                return {"data": {"feature_control": 1}}
            raise server.HTTPException(502, {"code": "POS_CORE_REQUEST_FAILED", "status_code": 409,
                                              "response": {"code": "FEATURE_STATE_CHANGED"}})
        self.patches(fake)
        with self.assertRaises(server.HTTPException) as raised:
            await server.change_business_pos_features("b1", server.PosFeatureChange(business={"kot": False}, reason="Kitchen refit", expected_version="old"), REQUEST)
        self.assertEqual(raised.exception.status_code, 409)
        self.assertEqual(raised.exception.detail["code"], "FEATURE_STATE_CHANGED")
        self.assertIn("Reload", raised.exception.detail["message"])

    async def test_change_needs_a_reason_and_write_permission(self):
        self.common()
        self.patches(self.pos({"feature_control": 1}))
        with self.assertRaises(server.HTTPException) as raised:
            await server.change_business_pos_features("b1", server.PosFeatureChange(business={"kot": False}), REQUEST)
        self.assertEqual(raised.exception.status_code, 400)

    async def test_auditor_cannot_change_switches(self):
        self.common(user=AUDITOR)
        fake = self.pos({"feature_control": 1})
        self.patches(fake)
        with self.assertRaises(server.HTTPException) as raised:
            await server.change_business_pos_features("b1", server.PosFeatureChange(business={"kot": False}, reason="Kitchen refit"), REQUEST)
        self.assertEqual(raised.exception.status_code, 403)
        self.assertEqual(fake.calls, [])


class NotProvidedTests(unittest.IsolatedAsyncioTestCase):
    def test_only_unsupported_resource_400_counts(self):
        self.assertTrue(server.pos_resource_not_provided(server.HTTPException(400, {"response": {"code": "UNSUPPORTED_SYNC_RESOURCE"}})))
        self.assertFalse(server.pos_resource_not_provided(server.HTTPException(502, {"code": "UNSUPPORTED_SYNC_RESOURCE"})))
        self.assertFalse(server.pos_resource_not_provided(server.HTTPException(400, {"code": "POS_TENANT_SCOPE_MISSING"})))

    async def test_dropped_resource_hides_old_rows_and_is_not_a_failure(self):
        coll = SimpleNamespace(update_many=AsyncMock())
        with patch.object(server, "db", {"pos_notifications": coll}),              patch.object(server, "record_pos_bridge_sync_run", new_callable=AsyncMock, return_value={"status": "not_provided"}) as run:
            result = await server.record_pos_resource_not_provided(
                "notifications", {"collection": "pos_notifications"}, "b1", ADMIN, "now")
        self.assertEqual(result["status"], "not_provided")
        self.assertEqual(coll.update_many.await_args.args[0], {"business_id": "b1", "source_present": {"$ne": False}})
        self.assertEqual(run.await_args.args[3], "not_provided")


class AdvertisedExportTests(unittest.IsolatedAsyncioTestCase):
    async def check(self, capabilities, endpoint):
        server._POS_EXPORTS_CACHE.clear()
        with patch.object(server, "pos_headers_for_admin_business", new_callable=AsyncMock, return_value={}),              patch.object(server, "pos_core_session_request", new_callable=AsyncMock, return_value={"data": capabilities}):
            return await server.pos_exports_resource("x", {"endpoint": f"sync/export/{endpoint}"}, "b1")

    async def test_only_advertised_exports_are_requested(self):
        self.assertTrue(await self.check({"exports": ["hardware", "cashier-shifts"]}, "hardware"))
        self.assertFalse(await self.check({"exports": ["hardware"]}, "notifications"))

    async def test_a_pos_without_the_list_is_asked_as_before(self):
        self.assertTrue(await self.check({"product_commands": 1}, "notifications"))


class PlanPreviewTests(Base):
    async def test_preview_lists_gains_losses_and_limit_changes(self):
        class Rows:
            def __init__(self, rows): self.rows = rows
            async def to_list(self, _): return self.rows
        ents = {"starter": ["pos.basic", "tables.basic"], "pro": ["pos.basic", "tables.basic", "kot.basic", "qr.dynamic"]}
        lims = {"starter": [{"limit_code": "outlets.max", "value": 1}], "pro": [{"limit_code": "outlets.max", "value": 3}]}
        plans = {"p-starter": {"id": "p-starter", "name": "Starter", "slug": "starter"}, "p-pro": {"id": "p-pro", "name": "Pro", "slug": "pro", "pricing": {"monthly": 2999}}}
        slug = lambda q: plans[q["plan_id"]]["slug"]
        db = SimpleNamespace(
            plans=SimpleNamespace(find_one=AsyncMock(side_effect=lambda q, p=None: plans.get(q["id"]))),
            subscriptions=SimpleNamespace(find_one=AsyncMock(return_value={"id": "s1", "plan_id": "p-starter", "status": "active", "billing_cycle": "monthly"})),
            plan_entitlements=SimpleNamespace(find=lambda q, p=None: Rows([{"feature_code": c} for c in ents[slug(q)]])),
            plan_limits=SimpleNamespace(find=lambda q, p=None: Rows(lims[slug(q)])),
            business_entitlement_overrides=SimpleNamespace(count_documents=AsyncMock(return_value=1)),
            business_limit_overrides=SimpleNamespace(count_documents=AsyncMock(return_value=0)),
            business_addons=SimpleNamespace(count_documents=AsyncMock(return_value=2)),
        )
        self.common(db=db)
        result = await server.preview_plan_change("b1", REQUEST, plan_id="p-pro")
        self.assertEqual(result["gained"], ["kot", "qr-studio"])
        self.assertEqual(result["lost"], [])
        self.assertEqual(result["limits"], [{"key": "outlets", "before": 1, "after": 3}])
        self.assertEqual((result["pos_plan_before"], result["pos_plan_after"]), ("starter", "growth"))
        self.assertEqual((result["overrides_kept"], result["addons_kept"]), (1, 2))
        self.assertTrue(result["available_in_pos"])


class QrStudioMappingTests(unittest.TestCase):
    def test_qr_studio_follows_qr_features_and_the_qr_module_switch(self):
        ents = {"plan": {"slug": "pro"}, "features": {"qr.dynamic": True}, "limits": {}, "module_overrides": {}}
        self.assertIn("qr-studio", server.pos_entitlement_payload(ents)["enabled_features"])
        ents["module_overrides"] = {"qr_codes": False, "analytics": False}
        ents["features"]["reports.basic"] = True
        features = server.pos_entitlement_payload(ents)["enabled_features"]
        self.assertNotIn("qr-studio", features)
        self.assertNotIn("reports", features)



class EntitlementRetryTests(unittest.TestCase):
    def test_failed_delivery_is_retried_only_after_the_cool_down(self):
        from datetime import datetime, timedelta, timezone
        now = datetime(2026, 12, 4, 17, 0, tzinfo=timezone.utc)
        recent = {"status": "failed", "finished_at": (now - timedelta(minutes=5)).isoformat()}
        old = {"status": "failed", "finished_at": (now - timedelta(minutes=16)).isoformat()}
        self.assertFalse(server.entitlement_retry_due(recent, now))
        self.assertTrue(server.entitlement_retry_due(old, now))
        self.assertTrue(server.entitlement_retry_due({"status": "failed"}, now))



class PlanParityTests(unittest.TestCase):
    def test_business_plan_grants_every_pos_enterprise_feature(self):
        """The POS Enterprise plan has all nine switchable features; the AdminCore plan that maps to it must grant them."""
        features = {code: True for code in server.PLATFORM_CORE_FEATURES + server.BUSINESS_FEATURES}
        payload = server.pos_entitlement_payload({"plan": {"slug": "business"}, "features": features, "limits": {}, "module_overrides": {}})
        for key in ("table-management", "kot", "qr-studio", "inventory", "barcode", "batch-tracking",
                    "outlet-inventory-allocation", "outlet-purchase-orders", "delivery-route-plan"):
            self.assertIn(key, payload["enabled_features"])
        self.assertIn("products.barcode", server.FEATURE_TO_MODULE)


if __name__ == "__main__":
    unittest.main()

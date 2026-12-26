"""Security and reliability fixes from the 25 December 2026 review."""
import asyncio
import os
import threading
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import jwt as pyjwt
from fastapi import HTTPException
from pydantic import ValidationError

from testing_support import patch_shared, patch_shared_multiple

with patch.dict(os.environ, {"MONGO_URL": "mongodb://127.0.0.1:27017", "DB_NAME": "admincore_hardening_tests"}):
    import server

import housekeeping
from core import security
from core.models import BusinessProvisionRequest, ClientCreate, LoginRequest, QRCodeCreate
from request_limits import SlidingWindowLimiter
from routes import auth, clients, qr_codes

STAFF = {"id": "root", "email": "root@taskoora.test", "role": "platform_admin", "business_ids": []}
AUDITOR = {"id": "aud", "email": "aud@taskoora.test", "role": "auditor", "business_ids": []}
OWNER_A = {"id": "oa", "email": "owner@a.test", "role": "business_owner", "business_ids": ["A"]}
# Manager at restaurant A, plain staff at restaurant B: the account-wide role says "manager".
MIXED = {"id": "mx", "email": "mixed@a.test", "role": "manager", "business_ids": ["A", "B"],
         "pos_links": {"A": {"role": "manager", "status": "active"}, "B": {"role": "staff", "status": "active"}}}


def request(headers=None, host="10.0.0.9"):
    return SimpleNamespace(headers=headers or {}, client=SimpleNamespace(host=host), cookies={}, base_url="https://hosting-provider.example/")


class ProvisioningIsStaffOnlyTests(unittest.IsolatedAsyncioTestCase):
    async def test_a_restaurant_owner_cannot_set_up_owner_logins(self):
        owner_lookup = AsyncMock()
        with patch_shared_multiple(get_current_user=AsyncMock(return_value=OWNER_A), POS_CORE_API_BASE_URL="https://pos.test",
                                   require_owner_email_allowed=owner_lookup, ensure_business_owner_user=AsyncMock()):
            with self.assertRaises(HTTPException) as caught:
                await server.provision_business_to_pos_endpoint(
                    "A", BusinessProvisionRequest(owner_email="victim@other.test", owner_password="long-enough-1", confirm_existing_owner=True), request())
        self.assertEqual(caught.exception.status_code, 403)
        owner_lookup.assert_not_awaited()  # refused before anything about the other owner is looked up


class OwnerContactsAreStaffOnlyTests(unittest.IsolatedAsyncioTestCase):
    async def test_restaurant_logins_cannot_read_or_change_owner_contacts(self):
        with patch_shared("get_current_user", AsyncMock(return_value=OWNER_A)):
            for call in (clients.list_clients(request(), business_id="A", status=None, search=None),
                         clients.create_client(ClientCreate(owner_name="X", email="x@x.test", phone="1", business_ids=["A"]), request()),
                         clients.delete_client("c1", request())):
                with self.assertRaises(HTTPException) as caught:
                    await call
                self.assertEqual(caught.exception.status_code, 403)


class QrCodesNeedAuthorityInThatBusinessTests(unittest.IsolatedAsyncioTestCase):
    async def manage(self, user, business_id):
        businesses = SimpleNamespace(find_one=AsyncMock(return_value={"id": business_id, "owner_id": "someone-else"}))
        with patch_shared("db", SimpleNamespace(businesses=businesses)):
            await qr_codes.require_qr_management(user, business_id)

    async def test_manager_of_one_restaurant_cannot_change_codes_where_they_are_staff(self):
        await self.manage(MIXED, "A")
        with self.assertRaises(HTTPException) as caught:
            await self.manage(MIXED, "B")
        self.assertEqual(caught.exception.status_code, 403)

    async def test_read_only_taskoora_staff_cannot_change_codes(self):
        await self.manage(STAFF, "A")
        with self.assertRaises(HTTPException):
            await self.manage(AUDITOR, "A")

    async def test_a_code_without_a_business_is_not_a_restaurants_to_change(self):
        with self.assertRaises(HTTPException):
            await self.manage(OWNER_A, "")

    def test_printed_codes_use_taskooras_address_not_the_hosting_providers(self):
        with patch.dict(os.environ, {"FRONTEND_URL": "https://admin.taskoora.com", "PUBLIC_API_BASE_URL": ""}), \
             patch.dict(qr_codes.PRODUCTION_CONFIG_STATUS, {"production": True}):
            self.assertEqual(qr_codes.public_api_base_url(request()), "https://admin.taskoora.com/api")
        with patch.dict(os.environ, {"PUBLIC_API_BASE_URL": "https://go.taskoora.com/"}):
            self.assertEqual(qr_codes.public_api_base_url(request()), "https://go.taskoora.com/api")


class SignInCannotFreezeTheServerTests(unittest.IsolatedAsyncioTestCase):
    async def test_password_checks_run_off_the_main_loop(self):
        main = threading.get_ident()
        ran_on = await security.off_loop(threading.get_ident)
        self.assertNotEqual(ran_on, main)

    async def test_the_loop_keeps_answering_while_passwords_are_checked(self):
        hashed = security.hash_password("a-real-password-1")
        ticks = 0

        async def heartbeat():
            nonlocal ticks
            while True:
                await asyncio.sleep(0.005)
                ticks += 1

        beat = asyncio.create_task(heartbeat())
        results = await asyncio.gather(*[security.off_loop(security.verify_password, "wrong", hashed) for _ in range(6)])
        beat.cancel()
        self.assertEqual(results, [False] * 6)
        self.assertGreater(ticks, 5)  # blocked on the loop this would stay at 0 or 1

    def test_oversized_sign_in_fields_are_refused(self):
        with self.assertRaises(ValidationError):
            LoginRequest(email="a" * 300 + "@x.test", password="x")
        with self.assertRaises(ValidationError):
            LoginRequest(email="a@x.test", password="p" * 5000)
        with self.assertRaises(ValidationError):
            auth.ForgotPasswordRequest(email="a" * 100000)


class RequestLimiterTests(unittest.TestCase):
    def test_allows_up_to_the_limit_then_asks_to_wait_then_recovers(self):
        limiter = SlidingWindowLimiter(3, window_seconds=60)
        self.assertEqual([limiter.retry_after("ip", now=t) for t in (0, 1, 2)], [0, 0, 0])
        self.assertGreater(limiter.retry_after("ip", now=3), 0)
        self.assertEqual(limiter.retry_after("other", now=3), 0)
        self.assertEqual(limiter.retry_after("ip", now=61), 0)

    def test_memory_stays_bounded_under_a_flood_of_different_addresses(self):
        limiter = SlidingWindowLimiter(5, window_seconds=60, max_keys=100)
        for index in range(5000):
            limiter.retry_after(f"addr-{index}", now=index * 0.001)
        self.assertLessEqual(len(limiter.hits), 100)

    def test_a_forged_visitor_address_does_not_change_the_network_key(self):
        forged = request({"x-forwarded-for": "203.0.113.77, 198.51.100.4"})
        with patch.dict(os.environ, {"TRUST_PROXY_HEADERS": "true"}):
            self.assertEqual(security.client_ip_for(forged), "203.0.113.77")   # what the sender claimed
            self.assertEqual(security.network_key_for(forged), "198.51.100.4")  # what our hosting added
            # Render's network reports the real caller in CF-Connecting-IP; a changing forwarded chain does not matter.
            for chain in ("203.0.113.1, 10.1.1.1", "203.0.113.2, 10.2.2.2"):
                direct = request({"x-forwarded-for": chain, "cf-connecting-ip": "192.0.2.50"})
                self.assertEqual(security.network_key_for(direct), "192.0.2.50")
        with patch.dict(os.environ, {"TRUST_PROXY_HEADERS": "false"}):
            self.assertEqual(security.network_key_for(forged), "10.0.0.9")


class SignInRoutesAreRateLimitedTests(unittest.TestCase):
    def test_a_flood_of_sign_in_attempts_gets_429_and_other_routes_do_not(self):
        from fastapi.testclient import TestClient
        with patch.object(server, "AUTH_SOURCE_LIMITER", SlidingWindowLimiter(2)), \
             patch.object(server, "AUTH_NETWORK_LIMITER", SlidingWindowLimiter(100)), \
             patch_shared("db", SimpleNamespace(login_attempts=SimpleNamespace(find_one=AsyncMock(return_value={"locked_until": datetime.now(timezone.utc) + timedelta(minutes=5)})))):
            client = TestClient(server.app, raise_server_exceptions=False)
            headers = {"X-Requested-With": "XMLHttpRequest"}
            body = {"email": "a@x.test", "password": "wrong"}
            codes = [client.post("/api/auth/login", json=body, headers=headers).status_code for _ in range(4)]
            limited = client.post("/api/auth/login", json=body, headers=headers)
            self.assertEqual(codes[:2], [429, 429])  # the account lock answers the first two...
            self.assertIn("Retry-After", limited.headers)
            self.assertIn("Wait a minute", limited.json()["detail"])  # ...then the flood limit answers
            self.assertEqual(client.get("/api/auth/config").status_code, 200)


class SignOutTests(unittest.IsolatedAsyncioTestCase):
    async def sign_out_with(self, payload):
        token = pyjwt.encode({**payload, "exp": datetime.now(timezone.utc) + timedelta(minutes=5)}, auth.JWT_SECRET, algorithm=auth.JWT_ALGORITHM)
        users = SimpleNamespace(update_one=AsyncMock())
        req = SimpleNamespace(cookies={"access_token": token}, headers={}, client=None)
        with patch_shared("db", SimpleNamespace(users=users)):
            await auth.logout(req, SimpleNamespace(delete_cookie=lambda *a, **k: None))
        return users.update_one

    async def test_a_half_finished_sign_in_cannot_sign_someone_out_everywhere(self):
        update = await self.sign_out_with({"sub": "u1", "type": "mfa"})
        update.assert_not_awaited()

    async def test_a_real_session_signs_out_only_its_own_version(self):
        update = await self.sign_out_with({"sub": "u1", "type": "access", "tv": 4})
        query = update.await_args.args[0]
        self.assertEqual(query["id"], "u1")
        self.assertIn(4, query["$expr"]["$eq"])


class HousekeepingTests(unittest.IsolatedAsyncioTestCase):
    async def test_only_old_short_lived_records_are_removed(self):
        now = datetime(2027, 1, 31, tzinfo=timezone.utc)
        make = lambda: SimpleNamespace(delete_many=AsyncMock(return_value=SimpleNamespace(deleted_count=2)))
        db = SimpleNamespace(pos_bridge_sync_runs=make(), pos_change_jobs=make(), password_resets=make(), audit_logs=make(), billing_payments=make())
        removed = await housekeeping.prune(db, now)
        self.assertEqual(removed, {"pos_bridge_sync_runs": 2, "pos_change_jobs": 2, "password_resets": 2})
        self.assertEqual(db.pos_bridge_sync_runs.delete_many.await_args.args[0], {"created_at": {"$lt": "2027-01-01T00:00:00+00:00"}})
        jobs = db.pos_change_jobs.delete_many.await_args.args[0]
        self.assertEqual(jobs["status"], "synced")  # failed or waiting jobs are never removed
        db.audit_logs.delete_many.assert_not_awaited()
        db.billing_payments.delete_many.assert_not_awaited()


class ApiDocsTests(unittest.TestCase):
    def test_docs_pages_follow_the_production_switch(self):
        with open(server.__file__, encoding="utf-8") as handle:
            source = handle.read()
        self.assertIn('openapi_url="/openapi.json" if _API_DOCS_ON else None', source)
        self.assertIn('not PRODUCTION_CONFIG_STATUS.get("production")', source)


if __name__ == "__main__":
    unittest.main()


class PosRequestPacingTests(unittest.TestCase):
    def test_a_slow_pos_answer_does_not_hold_up_the_next_caller(self):
        import time
        started = []

        class SlowSession:
            def request(self, method, url, **kwargs):
                started.append(time.monotonic())
                time.sleep(0.4)  # a slow POS
                return SimpleNamespace(status_code=200, headers={})

        with patch.object(server, "POS_CORE_REQUEST_INTERVAL_SECONDS", 0.05), patch.object(server, "pos_next_request_at", 0.0), \
             patch.object(server, "POS_CORE_RATE_LIMIT_UNTIL", 0.0):
            threads = [threading.Thread(target=server.send_pos_request, args=(SlowSession(), "GET", "https://pos.test/x")) for _ in range(3)]
            begin = time.monotonic()
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
            total = time.monotonic() - begin
        gaps = [later - earlier for earlier, later in zip(sorted(started), sorted(started)[1:])]
        self.assertTrue(all(gap >= 0.045 for gap in gaps), gaps)  # still paced...
        self.assertLess(total, 0.9)  # ...but not one after another (that would take 1.2 s or more)


class PaymentReportTests(unittest.IsolatedAsyncioTestCase):
    async def test_a_payment_with_no_method_recorded_does_not_break_the_report(self):
        import pos_projection
        from bson.decimal128 import Decimal128
        # What MongoDB returns when a payment has none of the method fields: the key is simply absent.
        facet = [{"methods": [{"_id": {"currency": "INR"}, "amount": Decimal128("120.50")},
                              {"_id": {"method": "upi", "currency": "INR"}, "amount": Decimal128("300")}],
                  "refunds": [{"_id": "none", "count": 2}]}]
        collection = SimpleNamespace(aggregate=lambda pipeline: SimpleNamespace(to_list=AsyncMock(return_value=facet)))
        groups = await pos_projection.payment_groups(collection, {})
        self.assertEqual([row["method"] for row in groups["by_method"]], ["unspecified", "upi"])
        self.assertEqual(groups["by_refund"], [{"refund_status": "none", "count": 2}])


class AccountLockNoticeTests(unittest.IsolatedAsyncioTestCase):
    async def test_the_owner_is_told_once_when_the_whole_account_is_locked(self):
        import auth_guard
        store = {}

        class Attempts:
            async def find_one(self, query):
                return store.get(query["_id"])

            async def update_one(self, query, update, upsert=False):
                store[query["_id"]] = {**store.get(query["_id"], {}), **update["$set"]}

        now = datetime.now(timezone.utc)
        results = [await auth_guard.record_failed_attempt(Attempts(), "boss@taskoora.test", f"10.0.{index}.1", now)
                   for index in range(auth_guard.MAX_ACCOUNT_FAILED_ATTEMPTS + 3)]
        self.assertEqual(results.count(True), 1)
        self.assertTrue(results[auth_guard.MAX_ACCOUNT_FAILED_ATTEMPTS - 1])
        self.assertIn("account_locked", auth.SECURITY_NOTICES)

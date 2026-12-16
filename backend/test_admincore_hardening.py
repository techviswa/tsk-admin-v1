"""Regression tests for the 2026-11-29 AdminCore hardening pass."""
import os
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
from testing_support import patch_shared

with patch.dict(os.environ, {"MONGO_URL": "mongodb://127.0.0.1:27017", "DB_NAME": "admincore_hardening_tests"}):
    import server
    import mfa
    from production_config import validate_production_config


class BridgeIdentityTests(unittest.IsolatedAsyncioTestCase):
    async def test_bridge_never_borrows_a_tenant_account(self):
        users = SimpleNamespace(find_one=AsyncMock(return_value=None))
        with patch_shared("db", SimpleNamespace(users=users)):
            user = await server.get_pos_bridge_system_user()
        self.assertEqual(user["id"], "pos-bridge-system")
        self.assertEqual(users.find_one.await_count, 1)
        query = users.find_one.await_args.args[0]
        self.assertEqual(query["role"], "platform_admin")

    async def test_bridge_uses_an_active_platform_admin_without_password_hash(self):
        admin = {"id": "a1", "role": "platform_admin", "email": "ops@example.test"}
        users = SimpleNamespace(find_one=AsyncMock(return_value=admin))
        with patch_shared("db", SimpleNamespace(users=users)):
            self.assertEqual(await server.get_pos_bridge_system_user(), admin)
        projection = users.find_one.await_args.args[1]
        self.assertEqual(projection.get("password_hash"), 0)

    async def test_pos_billing_lookup_rejects_operator_objects(self):
        with self.assertRaises(server.HTTPException) as raised:
            await server.admin_business_for_pos("biz", {"$ne": None})
        self.assertEqual(raised.exception.status_code, 400)


class ClientOwnershipTests(unittest.IsolatedAsyncioTestCase):
    async def test_tenant_manager_cannot_manage_unassigned_clients(self):
        manager = {"id": "m1", "role": "manager", "business_ids": ["b1"]}
        with self.assertRaises(server.HTTPException) as raised:
            await server.validate_client_business_ids(manager, [])
        self.assertEqual(raised.exception.status_code, 403)

    async def test_platform_staff_may_manage_unassigned_clients(self):
        await server.validate_client_business_ids({"id": "p1", "role": "platform_admin"}, [])


class CorsTests(unittest.TestCase):
    def test_production_does_not_trust_local_origins(self):
        origins = server.cors_allowed_origins(True, "https://admin.example.com", [])
        self.assertEqual(origins, ["https://admin.example.com"])

    def test_development_allows_local_frontends(self):
        origins = server.cors_allowed_origins(False, "http://localhost:3001", ["https://staging.example.com"])
        self.assertIn("http://127.0.0.1:3000", origins)
        self.assertIn("https://staging.example.com", origins)
        self.assertEqual(len(origins), len(set(origins)))


class BodySizeLimitTests(unittest.IsolatedAsyncioTestCase):
    async def test_chunked_body_over_limit_is_refused(self):
        async def echo(scope, receive, send):
            while True:
                message = await receive()
                if not message.get("more_body"):
                    break
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"ok"})

        limited = server.BodySizeLimitMiddleware(echo, max_bytes=10)

        async def chunks():
            for _ in range(5):
                yield b"0123456789"

        transport = httpx.ASGITransport(app=limited)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            refused = await client.post("/upload", content=chunks())
            accepted = await client.post("/upload", content=b"small")
        self.assertEqual(refused.status_code, 413)
        self.assertEqual(accepted.status_code, 200)

    async def test_app_that_answers_the_refusal_itself_still_completes(self):
        # FastAPI turns body-read failures into its own 400 and then keeps reading for disconnects.
        async def parser(scope, receive, send):
            try:
                while (await receive()).get("more_body"):
                    pass
            except server.RequestBodyTooLarge:
                await send({"type": "http.response.start", "status": 400, "headers": []})
                await send({"type": "http.response.body", "body": b"refused", "more_body": True})
                message = await receive()  # must not raise a second time
                self.assertEqual(message.get("body", b""), b"")
                await send({"type": "http.response.body", "body": b""})

        async def chunks():
            for _ in range(5):
                yield b"0123456789"

        transport = httpx.ASGITransport(app=server.BodySizeLimitMiddleware(parser, max_bytes=10))
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.post("/upload", content=chunks())
        self.assertEqual(response.status_code, 400)


class MfaKeyRotationTests(unittest.TestCase):
    def test_secrets_survive_adding_a_dedicated_mfa_key(self):
        with patch.dict(os.environ, {"JWT_SECRET": "session-secret-one", "MFA_ENCRYPTION_KEY": ""}):
            token = mfa.encrypt_secret("JBSWY3DPEHPK3PXP")
        with patch.dict(os.environ, {"JWT_SECRET": "session-secret-one", "MFA_ENCRYPTION_KEY": "dedicated-mfa-key"}):
            self.assertEqual(mfa.decrypt_secret(token), "JBSWY3DPEHPK3PXP")

    def test_dedicated_key_survives_session_secret_rotation(self):
        with patch.dict(os.environ, {"JWT_SECRET": "session-secret-one", "MFA_ENCRYPTION_KEY": "dedicated-mfa-key"}):
            token = mfa.encrypt_secret("JBSWY3DPEHPK3PXP")
        with patch.dict(os.environ, {"JWT_SECRET": "session-secret-two", "MFA_ENCRYPTION_KEY": "dedicated-mfa-key"}):
            self.assertEqual(mfa.decrypt_secret(token), "JBSWY3DPEHPK3PXP")

    def test_unknown_key_is_rejected(self):
        with patch.dict(os.environ, {"JWT_SECRET": "one", "MFA_ENCRYPTION_KEY": "a"}):
            token = mfa.encrypt_secret("JBSWY3DPEHPK3PXP")
        with patch.dict(os.environ, {"JWT_SECRET": "two", "MFA_ENCRYPTION_KEY": "b", "MFA_PREVIOUS_KEYS": ""}):
            self.assertIsNone(mfa.decrypt_secret(token))


class FakeIndexCollection:
    def __init__(self, name="outlets", duplicates=None, indexes=None, fail=False):
        self.name = name
        self.duplicates = duplicates or []
        self.indexes = indexes or {"_id_": {}}
        self.fail = fail
        self.created = []
        self.dropped = []

    def aggregate(self, pipeline):
        rows = self.duplicates
        return SimpleNamespace(to_list=AsyncMock(return_value=rows))

    async def index_information(self):
        return self.indexes

    async def drop_index(self, name):
        self.dropped.append(name)

    async def create_index(self, keys, **options):
        if self.fail:
            raise server.PyMongoError("conflict")
        self.created.append((keys, options))


class IndexMaintenanceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        server.INDEX_FAILURES.clear()

    async def test_one_failed_index_is_recorded_without_raising(self):
        self.assertFalse(await server.ensure_index(FakeIndexCollection(fail=True), "id"))
        self.assertEqual(server.INDEX_FAILURES[0]["collection"], "outlets")

    async def test_plain_index_is_upgraded_when_values_are_unique(self):
        collection = FakeIndexCollection(indexes={"id_1": {"key": [("id", 1)]}})
        self.assertTrue(await server.ensure_unique_index(collection, "id"))
        self.assertEqual(collection.dropped, ["id_1"])
        self.assertEqual(collection.created, [("id", {"unique": True})])

    async def test_duplicates_keep_a_plain_index_and_are_reported(self):
        collection = FakeIndexCollection(duplicates=[{"_id": "dup", "count": 2}], indexes={"id_1": {}})
        await server.ensure_unique_index(collection, "id")
        self.assertEqual(collection.dropped, [])
        self.assertEqual(collection.created, [("id", {})])
        self.assertIn("duplicate", server.INDEX_FAILURES[0]["error"])


class IntegrationSecretTests(unittest.TestCase):
    def test_configs_are_sealed_at_rest_and_revealed_only_when_allowed(self):
        import secret_box
        with patch.dict(os.environ, {"JWT_SECRET": "session-secret-one", "MFA_ENCRYPTION_KEY": ""}):
            stored = {"id": "i1", "name": "Gateway", **secret_box.seal_config({"api_key": "sk_live_secret"})}
            self.assertNotIn("sk_live_secret", str(stored))
            self.assertEqual(stored["config"], {})
            owner_view = secret_box.present(stored, reveal=True)
            member_view = secret_box.present(stored, reveal=False)
        self.assertEqual(owner_view["config"], {"api_key": "sk_live_secret"})
        self.assertNotIn("config_ciphertext", owner_view)
        self.assertNotIn("config", member_view)
        self.assertTrue(member_view["config_configured"])

    def test_legacy_plaintext_rows_still_read(self):
        import secret_box
        legacy = {"id": "i2", "config": {"token": "abc"}}
        self.assertEqual(secret_box.present(legacy, reveal=True)["config"], {"token": "abc"})
        self.assertNotIn("config", secret_box.present(legacy, reveal=False))


class ProductionWarningTests(unittest.TestCase):
    def test_warnings_do_not_block_startup(self):
        environ = {
            "ENVIRONMENT": "production", "MONGO_URL": "mongodb://db", "DB_NAME": "admin",
            "JWT_SECRET": "x" * 40, "FRONTEND_URL": "https://admin.example.com",
            "POS_CORE_API_BASE_URL": "https://pos.example.com", "POS_CORE_API_KEY": "k" * 40,
        }
        status = validate_production_config(environ)
        self.assertTrue(status["ok"])
        self.assertTrue(any("MFA_ENCRYPTION_KEY" in item for item in status["warnings"]))
        self.assertTrue(any("REQUIRE_PLATFORM_MFA" in item for item in status["warnings"]))


if __name__ == "__main__":
    unittest.main()

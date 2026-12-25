"""Startup seeding never duplicates plans or modules, and never adds demo data to a database that has data."""
import os
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from testing_support import patch_shared

with patch.dict(os.environ, {"MONGO_URL": "mongodb://127.0.0.1:27017", "DB_NAME": "admincore_seed_tests"}):
    import server


class SeedSafetyTests(unittest.IsolatedAsyncioTestCase):
    def fake_db(self, businesses=1, users=1):
        return SimpleNamespace(
            users=SimpleNamespace(find_one=AsyncMock(return_value=None), count_documents=AsyncMock(return_value=users), insert_one=AsyncMock()),
            businesses=SimpleNamespace(count_documents=AsyncMock(return_value=businesses), insert_one=AsyncMock()),
            modules=SimpleNamespace(update_one=AsyncMock(), insert_one=AsyncMock()),
            plans=SimpleNamespace(update_one=AsyncMock(), insert_one=AsyncMock()))

    async def test_new_admin_email_on_live_adds_only_missing_reference_data(self):
        db = self.fake_db()
        with patch_shared("db", db), patch.dict(server.PRODUCTION_CONFIG_STATUS, {"production": True}), \
             patch.dict(os.environ, {"ADMIN_EMAIL": "new@taskoora.com", "ADMIN_PASSWORD": "a-long-password-123"}):
            await server.seed_data()
        db.plans.insert_one.assert_not_awaited()
        db.modules.insert_one.assert_not_awaited()
        self.assertTrue(all(call.kwargs.get("upsert") for call in db.plans.update_one.await_args_list))
        self.assertIn("$setOnInsert", db.plans.update_one.await_args_list[0].args[1])

    async def test_demo_data_is_never_added_to_a_database_with_data(self):
        db = self.fake_db(businesses=3, users=2)
        with patch_shared("db", db), patch.dict(server.PRODUCTION_CONFIG_STATUS, {"production": False}), \
             patch.dict(os.environ, {"ADMIN_EMAIL": "someone@example.com", "SEED_DEMO_DATA": "true"}):
            await server.seed_data()
        db.businesses.insert_one.assert_not_awaited()
        db.plans.insert_one.assert_not_awaited()
        db.users.insert_one.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()

"""Tenant rules found by the live-style isolation test: restaurant users cannot create restaurants."""
import os
import unittest
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException

from core.models import BusinessCreate
from testing_support import patch_shared

with patch.dict(os.environ, {"MONGO_URL": "mongodb://127.0.0.1:27017", "DB_NAME": "admincore_tenant_rules_tests"}):
    import server


class RestaurantCreationTests(unittest.IsolatedAsyncioTestCase):
    async def test_restaurant_owner_manager_and_staff_cannot_create_restaurants(self):
        body = BusinessCreate(name="x", type="restaurant", owner_email="someone@new.in", owner_password="Some-pass-123")
        for role in ("business_owner", "manager", "staff", "support_admin"):
            user = {"id": "u", "email": "o@a.in", "role": role, "business_ids": ["a"]}
            with patch_shared("get_current_user", AsyncMock(return_value=user)):
                with self.assertRaises(HTTPException) as caught:
                    await server.create_business(body, None)
            self.assertEqual(caught.exception.status_code, 403, role)


if __name__ == "__main__":
    unittest.main()

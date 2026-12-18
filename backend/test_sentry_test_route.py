import unittest
from unittest.mock import AsyncMock

from fastapi import HTTPException

import server
from testing_support import patch_shared


class SentryTestRouteTests(unittest.IsolatedAsyncioTestCase):
    async def test_only_super_admin_can_trigger_the_test_error(self):
        for role in ('platform_operations', 'platform_security', 'platform_auditor', 'business_owner'):
            with patch_shared('get_current_user', AsyncMock(return_value={'role': role})):
                with self.assertRaises(HTTPException) as caught:
                    await server.sentry_test_error(None)
                self.assertEqual(caught.exception.status_code, 403, role)

    async def test_super_admin_gets_a_findable_error(self):
        with patch_shared('get_current_user', AsyncMock(return_value={'role': 'platform_admin'})):
            with self.assertRaisesRegex(RuntimeError, r'^Sentry test error [0-9a-f]{6}$'):
                await server.sentry_test_error(None)


if __name__ == '__main__':
    unittest.main()

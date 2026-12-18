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


class SentryDeliveryTests(unittest.TestCase):
    def test_a_crash_inside_the_api_is_sent_to_sentry(self):
        # End to end through the real app and middleware, with a transport that records instead of sending.
        import sentry_sdk
        from sentry_sdk.transport import Transport
        from starlette.testclient import TestClient
        import error_reporting

        sent = []

        class Recorder(Transport):
            def capture_envelope(self, envelope):
                for item in envelope.items:
                    if item.type == 'event':
                        sent.append(item.payload.json)

        real_init = sentry_sdk.init
        try:
            with patch_shared('get_current_user', AsyncMock(return_value={'role': 'platform_admin'})):
                sentry_sdk.init = lambda *a, **k: real_init(*a, **{**k, 'transport': Recorder})
                self.assertTrue(error_reporting.init_error_reporting({'SENTRY_DSN': 'https://public@o0.ingest.sentry.io/0'}))
                response = TestClient(server.app, raise_server_exceptions=False).post(
                    '/api/operations/sentry-test', headers={'X-Requested-With': 'XMLHttpRequest'})
                sentry_sdk.flush(timeout=5)
        finally:
            sentry_sdk.init = real_init
            sentry_sdk.get_client().close(timeout=0)
            sentry_sdk.init()
        self.assertEqual(response.status_code, 500)
        messages = [str(event.get('exception', {}).get('values', [{}])[-1].get('value')) for event in sent]
        self.assertTrue(any(m.startswith('Sentry test error') for m in messages), messages)
        self.assertTrue(all('user' not in event for event in sent))

import os
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from pos_privacy import ProjectionPrivacy, contact_digest, digest_key_id, privacy_secrets, sanitize_projection
from testing_support import patch_shared, patch_shared_multiple

with patch.dict(os.environ, {"MONGO_URL": "mongodb://127.0.0.1:27017", "DB_NAME": "privacy_secret_tests"}):
    import server

BRIDGE = 'test-bridge-key-not-real-0001'
PRIVACY = 'test-privacy-digest-secret-0123456789abcdef'
# Produced by the POS's own customer-privacy.js (erasureMarker) with the two test secrets above.
POS_MARKER = {'customer_id': 'cust-1', 'erased_at': '2026-12-25T00:00:00Z',
              'digest_key_id': '20008a971b32a0bd',
              'phone_digest': 'c651251bd287bfbb18fc68cc547a177c814fa66f87cc77806e9d62558e8b0a4b',
              'email_digest': 'd8cdc03892e8906a143a21e2164bbe37785c55c99df2d4d7b402229c16738bf8'}
POS_BRIDGE_KEY_ID = 'd166975843fe7dc0'


class PrivacySecretChoiceTests(unittest.TestCase):
    def test_without_the_setting_the_bridge_key_is_used(self):
        self.assertEqual(privacy_secrets({}, BRIDGE), (BRIDGE, [], None))

    def test_separate_secret_is_current_and_bridge_key_becomes_previous(self):
        current, previous, problem = privacy_secrets({'PRIVACY_DIGEST_SECRET': PRIVACY,
                                                      'PRIVACY_DIGEST_PREVIOUS_SECRETS': 'older-one, ',
                                                      'POS_PRIVACY_PREVIOUS_KEYS': 'oldest'}, BRIDGE)
        self.assertEqual((current, previous, problem), (PRIVACY, [BRIDGE, 'older-one', 'oldest'], None))

    def test_unusable_settings_are_refused_with_a_reason(self):
        for value, words in [('too-short', 'at least 32'), (BRIDGE * 2, 'differ')]:
            bridge = BRIDGE * 2 if words == 'differ' else BRIDGE
            current, previous, problem = privacy_secrets({'PRIVACY_DIGEST_SECRET': value}, bridge)
            self.assertEqual(current, bridge)
            self.assertIn(words, problem)


class MatchesThePosTests(unittest.TestCase):
    def test_key_ids_and_digests_equal_the_pos_values(self):
        self.assertEqual(digest_key_id(PRIVACY), POS_MARKER['digest_key_id'])
        self.assertEqual(digest_key_id(BRIDGE), POS_BRIDGE_KEY_ID)
        self.assertEqual(contact_digest('phone', '+91 98765 43210', PRIVACY), POS_MARKER['phone_digest'])
        self.assertEqual(contact_digest('email', ' Guest@Example.COM ', PRIVACY), POS_MARKER['email_digest'])


class MarkerTests(unittest.TestCase):
    def setUp(self):
        current, previous, _ = privacy_secrets({'PRIVACY_DIGEST_SECRET': PRIVACY}, BRIDGE)
        self.privacy = ProjectionPrivacy(None, current, ['pos_bills'], previous)
        self.bill = {'id': 'bill', 'metadata': {'customer_phone': '9876543210', 'customerName': 'Asha'},
                     'created_at': '2026-12-01T00:00:00Z'}

    def erased(self, marker):
        return sanitize_projection(self.bill, [self.privacy.attach_digest_key(marker)], self.privacy.secret)

    def test_new_marker_from_the_pos_is_honoured(self):
        bill = dict(self.bill, metadata={'customer_phone': '+91 98765 43210'})
        result = sanitize_projection(bill, [self.privacy.attach_digest_key(POS_MARKER)], self.privacy.secret)
        self.assertTrue(result['privacy_erased'])

    def test_old_markers_made_with_the_bridge_key_still_work(self):
        old = {'customer_id': 'x', 'erased_at': '2026-12-20T00:00:00Z',
               'phone_digest': contact_digest('phone', '9876543210', BRIDGE)}
        self.assertTrue(self.erased({**old, 'digest_key_id': digest_key_id(BRIDGE)})['privacy_erased'])
        self.assertTrue(self.erased(old)['privacy_erased'])  # markers from before key ids existed

    def test_marker_from_an_unknown_secret_stops_loudly(self):
        with self.assertRaises(ValueError):
            self.privacy.attach_digest_key({**POS_MARKER, 'digest_key_id': digest_key_id('someone-elses-secret')})

    def test_erased_ids_start_with_the_current_secret(self):
        ids = self.privacy.erased_ids('cust-1')
        self.assertEqual(len(ids), 2)
        self.assertTrue(all(value.startswith('erased-') for value in ids))
        bridge_only = ProjectionPrivacy(None, BRIDGE, ['pos_bills'])
        self.assertEqual(ids[1], bridge_only.erased_ids('cust-1')[0])


class ErasedCustomerRowTests(unittest.IsolatedAsyncioTestCase):
    async def save(self, existing):
        current, previous, _ = privacy_secrets({'PRIVACY_DIGEST_SECRET': PRIVACY}, BRIDGE)
        privacy = ProjectionPrivacy(None, current, ['pos_customers'], previous)
        privacy.markers = AsyncMock(return_value=[privacy.attach_digest_key(POS_MARKER)])
        collection = SimpleNamespace(find_one=AsyncMock(return_value=existing), insert_one=AsyncMock(), update_one=AsyncMock())
        row = {'id': 'cust-1', 'business_id': 'pos-b', 'name': 'Asha', 'phone': '+91 98765 43210', 'created_at': '2026-11-01T00:00:00Z'}
        with patch_shared_multiple(db={'pos_customers': collection}, assert_pos_row_scope=AsyncMock(),
                                   local_outlet_id_for_pos_row=AsyncMock(return_value='')):
            with patch_shared('projection_privacy', return_value=privacy):
                await server.persist_bridge_pos_record(server.POS_BRIDGE_RESOURCES['customers'], row, 'local-b', {'id': 'admin'}, 'now')
        return privacy, collection

    async def test_row_saved_under_the_bridge_key_id_is_found_and_moved_not_duplicated(self):
        privacy, collection = await self.save({'id': 'kept', 'created_at': 'before'})
        query = collection.find_one.call_args.args[0]
        self.assertEqual(query['pos_external_id']['$in'], privacy.erased_ids('cust-1'))
        self.assertIn(ProjectionPrivacy(None, BRIDGE, []).erased_ids('cust-1')[0], query['pos_external_id']['$in'])
        collection.insert_one.assert_not_called()
        saved = collection.update_one.call_args.args[1]['$set']
        self.assertEqual(saved['pos_external_id'], privacy.erased_ids('cust-1')[0])
        self.assertEqual(saved['title'], 'Erased customer')
        self.assertIsNone(saved['contact'])

    async def test_new_erased_customer_is_stored_without_contact_details(self):
        privacy, collection = await self.save(None)
        saved = collection.insert_one.call_args.args[0]
        self.assertEqual(saved['pos_external_id'], privacy.erased_ids('cust-1')[0])
        self.assertNotIn('98765', str(saved))
        self.assertNotIn('Asha', str(saved))


if __name__ == '__main__':
    unittest.main()

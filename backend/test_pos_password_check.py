"""A new password is only reported as working after the POS really accepts it at sign-in."""
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pos_password_check as check


def reply(status, data=None):
    return SimpleNamespace(status_code=status, json=lambda: {"data": data or {}})


class SignInTests(unittest.TestCase):
    def test_accepted_password_signs_out_again(self):
        calls = []

        def fake_post(url, json=None, headers=None, timeout=None):
            calls.append((url, json, headers))
            return reply(200, {"session_id": "s-1"}) if url.endswith("/login") else reply(200)
        with patch.object(check.requests, "post", side_effect=fake_post):
            self.assertEqual(check.sign_in_and_out("https://pos", "a@b.in", "new-pass-1", "biz")[0], "confirmed")
        self.assertEqual(calls[0][1], {"email": "a@b.in", "password": "new-pass-1", "business_id": "biz"})
        self.assertEqual(calls[1], ("https://pos/api/auth/logout", None, {"x-cf-session-id": "s-1"}))

    def test_refused_and_unreachable(self):
        with patch.object(check.requests, "post", return_value=reply(401)):
            self.assertEqual(check.sign_in_and_out("https://pos", "a@b.in", "x", None)[0], "rejected")
        with patch.object(check.requests, "post", side_effect=check.requests.ConnectionError()):
            self.assertEqual(check.sign_in_and_out("https://pos", "a@b.in", "x", None)[0], "unknown")


class AfterSyncTests(unittest.IsolatedAsyncioTestCase):
    def fake_db(self, jobs):
        self.saved = []
        users = SimpleNamespace(
            update_one=AsyncMock(side_effect=lambda q, u: self.saved.append(u["$set"]["pos_password_check"]["status"])),
            find_one=AsyncMock(return_value={"email": "a@b.in", "pos_links": {"x": {"business_id": "biz"}}}))
        return SimpleNamespace(users=users, pos_profile_jobs=SimpleNamespace(find_one=AsyncMock(side_effect=jobs)))

    async def test_waits_for_the_pos_then_proves_the_password(self):
        db = self.fake_db([{"status": "pending", "event": {"operation_id": "op"}}, {"status": "synced", "event": {"operation_id": "op"}}])
        with patch.object(check, "sign_in_and_out", return_value=("confirmed", "ok")) as signin:
            result = await check.check_after_sync(db, "https://pos", "u1", "op", "new-pass-1", SimpleNamespace(warning=print), poll_seconds=0)
        self.assertEqual(result, "confirmed")
        self.assertEqual(self.saved, ["checking", "confirmed"])
        signin.assert_called_once_with("https://pos", "a@b.in", "new-pass-1", "biz")

    async def test_failed_update_and_newer_change(self):
        db = self.fake_db([{"status": "failed", "event": {"operation_id": "op"}}])
        self.assertEqual(await check.check_after_sync(db, "https://pos", "u1", "op", "p", SimpleNamespace(warning=print), poll_seconds=0), "not_sent")
        self.assertEqual(self.saved[-1], "not_sent")
        db = self.fake_db([{"status": "pending", "event": {"operation_id": "newer"}}])
        self.assertEqual(await check.check_after_sync(db, "https://pos", "u1", "op", "p", SimpleNamespace(warning=print), poll_seconds=0), "superseded")


if __name__ == "__main__":
    unittest.main()

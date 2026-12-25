"""Taskoora team: invite by email, change role, switch off, never lose the last Super admin."""
import os
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException

from testing_support import patch_shared

with patch.dict(os.environ, {"MONGO_URL": "mongodb://127.0.0.1:27017", "DB_NAME": "admincore_team_tests"}):
    import server  # noqa: F401  (loads shared modules the routes use)
import email_service
import routes.team as team
from test_email_and_backups import Coll as BaseColl

SMTP_ENV = {"SMTP_USERNAME": "contact@taskoora.com", "SMTP_PASSWORD": "x", "FRONTEND_URL": "https://admin.taskoora.com"}
ROOT = {"id": "root", "email": "root@taskoora.com", "name": "Viswa", "role": "platform_admin", "status": "active"}


class Coll(BaseColl):
    @staticmethod
    def _ok(doc, query):
        for key, cond in query.items():
            value = doc.get(key)
            if isinstance(cond, dict):
                if "$in" in cond and value not in cond["$in"]:
                    return False
                if "$ne" in cond and value == cond["$ne"]:
                    return False
                if "$nin" in cond and value in cond["$nin"]:
                    return False
                if "$gte" in cond and not (value is not None and value >= cond["$gte"]):
                    return False
            elif value != cond:
                return False
        return True

    def find(self, query, projection=None):
        docs = [dict(d) for d in self.docs if self._ok(d, query)]
        return SimpleNamespace(to_list=AsyncMock(return_value=docs))


class TeamTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = SimpleNamespace(
            users=Coll([dict(ROOT), {"id": "ops", "email": "ops@taskoora.com", "name": "Ops", "role": "platform_operations", "status": "active"},
                        {"id": "owner", "email": "owner@cafe.in", "name": "Owner", "role": "business_owner", "business_ids": ["b1"]}]),
            user_mfa=Coll([{"user_id": "root", "enabled": True}]), password_resets=Coll())
        self.sent = []

        async def fake_send(to, subject, text, html=None, **_):
            self.sent.append((to, subject, text))
            return True
        self.patches = [patch.object(team, "db", self.db), patch.object(team, "get_current_user", AsyncMock(return_value=dict(ROOT))),
                        patch.object(team, "create_audit_log", AsyncMock()), patch.dict(os.environ, SMTP_ENV),
                        patch.object(email_service, "send", side_effect=fake_send)]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()

    async def test_lists_only_taskoora_staff(self):
        result = await team.list_team(None)
        self.assertEqual({m["id"] for m in result["members"]}, {"root", "ops"})
        self.assertTrue(next(m for m in result["members"] if m["id"] == "root")["mfa_enabled"])

    async def test_invite_creates_an_account_and_emails_a_set_password_link(self):
        result = await team.invite_member(team.TeamInvite(name="Priya", email=" Priya@Taskoora.com ", role="platform_finance"), None)
        self.assertTrue(result["email_sent"])
        stored = next(u for u in self.db.users.docs if u["email"] == "priya@taskoora.com")
        self.assertEqual((stored["role"], stored["business_ids"]), ("platform_finance", []))
        self.assertIn("https://admin.taskoora.com/reset-password?token=", self.sent[0][2])
        self.assertIn("Finance", self.sent[0][2])
        link = [d for d in self.db.password_resets.docs if d["user_id"] == stored["id"]][0]
        self.assertGreater(link["expires_at"], link["created_at"])

    async def test_invites_are_refused_for_bad_input(self):
        for body, status in ((team.TeamInvite(name="X", email="ops@taskoora.com", role="platform_finance"), 409),
                             (team.TeamInvite(name="X", email="new@taskoora.com", role="business_owner"), 400),
                             (team.TeamInvite(name="", email="new@taskoora.com", role="platform_finance"), 400)):
            with self.assertRaises(HTTPException) as caught:
                await team.invite_member(body, None)
            self.assertEqual(caught.exception.status_code, status)

    async def test_only_super_admins_can_manage_the_team(self):
        with patch.object(team, "get_current_user", AsyncMock(return_value={"id": "ops", "role": "platform_operations"})):
            with self.assertRaises(HTTPException) as caught:
                await team.list_team(None)
        self.assertEqual(caught.exception.status_code, 403)

    async def test_switching_off_signs_out_and_the_last_super_admin_is_protected(self):
        await team.update_member("ops", team.TeamUpdate(status="disabled"), None)
        ops = next(u for u in self.db.users.docs if u["id"] == "ops")
        self.assertEqual((ops["status"], ops["token_version"]), ("disabled", 1))
        with self.assertRaises(HTTPException):
            await team.update_member("root", team.TeamUpdate(role="platform_auditor"), None)  # yourself
        await team.update_member("ops", team.TeamUpdate(status="active", role="platform_admin"), None)
        with patch.object(team, "get_current_user", AsyncMock(return_value={**ROOT, "id": "ops"})):
            await team.update_member("root", team.TeamUpdate(role="platform_auditor"), None)  # another super admin exists
            self.db.users.docs[0]["role"] = "platform_admin"
        self.db.users.docs[1]["status"] = "disabled"
        with patch.object(team, "get_current_user", AsyncMock(return_value={**ROOT, "id": "someone-else"})):
            with self.assertRaises(HTTPException) as caught:
                await team.update_member("root", team.TeamUpdate(status="disabled"), None)
        self.assertEqual(caught.exception.status_code, 409)

    async def test_send_link_refuses_switched_off_people(self):
        self.db.users.docs[1]["status"] = "disabled"
        with self.assertRaises(HTTPException) as caught:
            await team.send_password_link("ops", None)
        self.assertEqual(caught.exception.status_code, 409)


if __name__ == "__main__":
    unittest.main()

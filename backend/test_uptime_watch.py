"""AdminCore watches the POS: one alert after 3 failures, one 'back up', no repeats."""
import copy
import os
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

import email_service
import uptime_watch

ENV = {"SMTP_USERNAME": "founder@taskoora.com", "SMTP_PASSWORD": "x", "UPTIME_TARGETS": "POS server|https://api.example/health/ready,POS website|https://pos.example/"}


class Monitors:
    def __init__(self):
        self.docs = []

    def _get(self, url):
        return next((d for d in self.docs if d["url"] == url), None)

    async def find_one(self, query, projection=None):
        d = self._get(query["url"])
        return copy.deepcopy(d) if d else None

    async def update_one(self, query, update, upsert=False):
        d = self._get(query["url"])
        if d is None:
            if not upsert:
                return SimpleNamespace(modified_count=0)
            d = {"url": query["url"], **update.get("$setOnInsert", {})}
            self.docs.append(d)
        cond = query.get("status")
        if isinstance(cond, dict) and "$ne" in cond and d.get("status") == cond["$ne"]:
            return SimpleNamespace(modified_count=0)
        d.update(update["$set"])
        return SimpleNamespace(modified_count=1)

    async def find_one_and_update(self, query, update):
        d = self._get(query["url"])
        if not d or d.get("status") != query["status"]:
            return None
        before = copy.deepcopy(d)
        d.update(update["$set"])
        return before


class UptimeWatchTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db = SimpleNamespace(uptime_monitors=Monitors())
        self.sent = []
        self.server_up = True

        async def fake_send(to, subject, text, html=None, **_):
            self.sent.append((to, subject))
            return True
        self.patches = [patch.dict(os.environ, ENV), patch.object(email_service, "send", side_effect=fake_send)]
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)
        self.logger = SimpleNamespace(error=lambda *a: None, warning=lambda *a: None)
        self.t0 = datetime(2026, 12, 25, 10, 0, tzinfo=timezone.utc)

    def checker(self, url):
        if "api.example" in url:
            return (True, "HTTP 200") if self.server_up else (False, "ConnectTimeout")
        return True, "HTTP 200"

    async def round(self, minute):
        return await uptime_watch.run_once(self.db, self.logger, now=self.t0 + timedelta(minutes=minute), checker=self.checker)

    async def test_one_alert_after_three_failures_and_one_recovery_note(self):
        await self.round(0)
        self.server_up = False
        await self.round(5)
        await self.round(10)
        self.assertEqual(self.sent, [])  # two failures: no email yet
        await self.round(15)
        self.assertEqual(self.sent, [("founder@taskoora.com", "Taskoora alert: POS server is down")])
        await self.round(20)
        await self.round(25)
        self.assertEqual(len(self.sent), 1)  # still down: no repeats
        self.server_up = True
        await self.round(30)
        self.assertEqual(self.sent[-1], ("founder@taskoora.com", "Taskoora: POS server is back up"))
        await self.round(35)
        self.assertEqual(len(self.sent), 2)  # up again: nothing more

    async def test_a_single_blip_sends_nothing(self):
        self.server_up = False
        await self.round(0)
        await self.round(5)
        self.server_up = True
        await self.round(10)
        self.server_up = False
        await self.round(15)
        await self.round(20)
        self.assertEqual(self.sent, [])

    def test_recovery_email_says_how_long_it_was_down(self):
        subject, text, _ = uptime_watch.up_email("POS server", "https://x", "2026-12-25T10:05:00+00:00", datetime(2026, 12, 25, 11, 20, tzinfo=timezone.utc))
        self.assertIn("1 h 15 min", text)
        self.assertIn("03:35 PM IST", text)  # 10:05 UTC = 3:35 PM in India

    def test_alerts_go_to_the_founder_mailbox_by_default(self):
        self.assertEqual(uptime_watch.alert_address({"SMTP_USERNAME": "a@taskoora.com"}), "a@taskoora.com")
        self.assertEqual(uptime_watch.alert_address({"SMTP_USERNAME": "a@taskoora.com", "UPTIME_ALERT_EMAIL": "b@x.in"}), "b@x.in")
        self.assertEqual([u for _, u in uptime_watch.targets({})], ["https://api.taskoora.com/health/ready", "https://pos.taskoora.com/"])


if __name__ == "__main__":
    unittest.main()

"""Home page data: a daily sales trend in Indian days, and an attention list that only staff can see."""
import os
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from testing_support import patch_shared

with patch.dict(os.environ, {"MONGO_URL": "mongodb://127.0.0.1:27017", "DB_NAME": "admincore_dashboard_home_tests"}):
    import server
import routes.dashboard

REQUEST = SimpleNamespace(cookies={}, headers={})
ADMIN = {"id": "root", "email": "root@x.com", "role": "platform_admin", "business_ids": []}
OWNER = {"id": "o", "email": "o@x.com", "role": "business_owner", "business_ids": ["b1"]}


class Cursor:
    def __init__(self, rows):
        self.rows = rows

    def __aiter__(self):
        self._it = iter(self.rows)
        return self

    async def __anext__(self):
        try:
            return next(self._it)
        except StopIteration:
            raise StopAsyncIteration

    async def to_list(self, _):
        return self.rows


def ist_today():
    return (datetime.now(timezone.utc) + timedelta(hours=5, minutes=30)).date()


class SalesTrendTests(unittest.IsolatedAsyncioTestCase):
    async def trend(self, rows):
        bills = SimpleNamespace(aggregate=lambda pipeline: Cursor(rows))
        with patch_shared("get_current_user", new_callable=AsyncMock, return_value=ADMIN), \
             patch_shared("pos_read_filter", new_callable=AsyncMock, return_value={"business_id": "b1"}), \
             patch_shared("db", SimpleNamespace(pos_bills=bills)):
            return await routes.dashboard.get_sales_trend(REQUEST, business_id="b1", days=7)

    async def test_every_day_is_present_and_empty_days_are_zero(self):
        today = ist_today().isoformat()
        result = await self.trend([{"_id": {"day": today, "currency": "INR"}, "amount": 1250.5, "bills": 3}])
        self.assertEqual(len(result["days"]), 7)
        self.assertEqual(result["days"][-1], {"date": today, "amount": 1250.5, "bills": 3})
        self.assertEqual(result["days"][0]["amount"], 0)
        self.assertEqual(result["currency"], "INR")

    async def test_mixed_currencies_are_never_added_together(self):
        today = ist_today().isoformat()
        result = await self.trend([{"_id": {"day": today, "currency": "INR"}, "amount": 10, "bills": 1},
                                   {"_id": {"day": today, "currency": "USD"}, "amount": 5, "bills": 1}])
        self.assertEqual(result["currency"], "mixed")
        self.assertIsNone(result["days"][-1]["amount"])
        self.assertEqual(result["days"][-1]["bills"], 2)


class AttentionTests(unittest.IsolatedAsyncioTestCase):
    def fake_db(self, subscriptions, failed_jobs=(), setup_required=()):
        def businesses_find(query, projection):
            if query.get("pos_connection_state"):
                return Cursor([{"id": b} for b in setup_required])
            return Cursor([{"id": "b1", "name": "Cafe One"}, {"id": "b2", "name": "Cafe Two"}])
        return SimpleNamespace(
            businesses=SimpleNamespace(find=businesses_find),
            subscriptions=SimpleNamespace(find=lambda *a, **k: Cursor(subscriptions),
                                          aggregate=lambda pipeline: Cursor([{"_id": "trial", "count": 1}])),
            pos_change_jobs=SimpleNamespace(aggregate=lambda pipeline: Cursor(list(failed_jobs))),
        )

    async def test_urgent_items_come_first_and_link_to_the_fix(self):
        soon = (datetime.now(timezone.utc) + timedelta(days=3, hours=1)).isoformat()
        db = self.fake_db(
            [{"business_id": "b1", "status": "trial", "trial_end": soon}, {"business_id": "b2", "status": "past_due"}],
            failed_jobs=[{"_id": {"business_id": "b1", "plan": True}, "count": 1}])
        with patch_shared("get_current_user", new_callable=AsyncMock, return_value=ADMIN), \
             patch_shared("db", db):
            result = await routes.dashboard.get_attention_items(REQUEST)
        titles = [item["title"] for item in result["items"]]
        self.assertEqual(titles[0:2], ["Plan change has not reached the POS", "Payment overdue"])
        self.assertIn("Trial ends in 3 days", titles)
        self.assertTrue(all(item["link"].startswith("/") for item in result["items"]))
        self.assertEqual(result["items"][0]["business_name"], "Cafe One")

    async def test_business_owners_do_not_see_the_platform_list(self):
        with patch_shared("get_current_user", new_callable=AsyncMock, return_value=OWNER):
            with self.assertRaises(server.HTTPException) as raised:
                await routes.dashboard.get_attention_items(REQUEST)
        self.assertEqual(raised.exception.status_code, 403)


if __name__ == "__main__":
    unittest.main()

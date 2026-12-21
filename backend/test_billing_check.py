import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from fastapi import HTTPException

import saas_billing
import server
from testing_support import patch_shared

KEYS = {"RAZORPAY_KEY_ID": "rzp_test_abc", "RAZORPAY_KEY_SECRET": "topsecret", "RAZORPAY_WEBHOOK_SECRET": "hook"}


class Client:
    def __init__(self, error=None):
        self.error = error

    def list_subscriptions(self):
        if self.error:
            raise self.error
        return {"items": []}


async def run(fn, *args):
    return fn(*args)


def service(environ, client=None):
    return saas_billing.SaasBilling(None, None, None, None, None, run, client=client, environ=environ)


class BillingCheckTests(unittest.IsolatedAsyncioTestCase):
    async def test_working_test_keys(self):
        result = await service(KEYS, Client()).check_connection()
        self.assertEqual(result, {"configured": True, "mode": "test", "subscriptions_ok": True, "error": None})
        self.assertNotIn("topsecret", json.dumps(result))

    async def test_live_keys_are_recognised_and_refusals_are_explained(self):
        error = saas_billing.BillingError(400, "Razorpay: not enabled", "RAZORPAY_ERROR")
        result = await service({**KEYS, "RAZORPAY_KEY_ID": "rzp_live_abc"}, Client(error)).check_connection()
        self.assertEqual((result["mode"], result["subscriptions_ok"], result["error"]), ("live", False, "Razorpay: not enabled"))

    async def test_missing_keys_do_not_crash(self):
        result = await service({}).check_connection()
        self.assertEqual((result["configured"], result["mode"], result["subscriptions_ok"]), (False, None, False))

    async def test_live_keys_never_reuse_a_plan_created_with_test_keys(self):
        created = []

        class PlanClient:
            def create_plan(self, payload):
                created.append(payload)
                return {"id": f"plan_{len(created)}"}

        plan = {"id": "p1", "slug": "starter", "pricing": {"monthly": 999}}

        class Plans:
            async def update_one(self, _query, update):
                for path, value in update["$set"].items():
                    plan.setdefault("razorpay_plans", {})[path.split(".", 1)[1]] = value

        db = SimpleNamespace(plans=Plans())

        def billing(key_id):
            return saas_billing.SaasBilling(db, None, None, None, None, run, client=PlanClient(), environ={**KEYS, "RAZORPAY_KEY_ID": key_id})

        self.assertEqual(await billing("rzp_test_a").razorpay_plan_id(plan, "monthly"), "plan_1")
        self.assertEqual(await billing("rzp_test_a").razorpay_plan_id(plan, "monthly"), "plan_1")
        self.assertEqual(await billing("rzp_live_a").razorpay_plan_id(plan, "monthly"), "plan_2")

    async def test_restaurant_owners_cannot_use_it(self):
        with patch_shared("get_current_user", AsyncMock(return_value={"role": "business_owner"})):
            with self.assertRaises(HTTPException) as caught:
                await server.check_billing_connection(None)
        self.assertEqual(caught.exception.status_code, 403)


if __name__ == "__main__":
    unittest.main()

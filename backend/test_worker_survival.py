"""A lost or unrenewable import lease must stop that one import, never the background worker running it."""
import asyncio
import unittest
from types import SimpleNamespace

from fastapi import HTTPException

import pos_reconciliation
from pos_reconciliation import import_lease


class Leases:
    """Stands in for the lease collection: the first renewal fails the way `renew_result` says."""

    def __init__(self, renew_result):
        self.renew_result = renew_result
        self.released = 0

    async def find_one_and_update(self, query, update, **_):
        return {"_id": query["_id"], "owner": update["$set"]["owner"]}

    async def update_one(self, query, update):
        if "until" in update["$set"] and self.renew_result is not None and not getattr(self, "renewed", False):
            self.renewed = True
            if isinstance(self.renew_result, Exception):
                raise self.renew_result
            return SimpleNamespace(matched_count=self.renew_result)
        self.released += 1
        return SimpleNamespace(matched_count=1)


class LeaseLossTests(unittest.IsolatedAsyncioTestCase):
    async def run_import(self, leases, work):
        async with import_lease(leases, "biz", "bills", seconds=0.03):
            await work()

    async def test_lost_lease_becomes_a_retryable_error_not_a_cancellation(self):
        for failure in (0, ConnectionError("database unreachable")):
            with self.subTest(failure=failure):
                with self.assertRaises(HTTPException) as caught:
                    await self.run_import(Leases(failure), lambda: asyncio.sleep(5))
                self.assertEqual(caught.exception.detail["code"], "POS_IMPORT_BUSY")
                self.assertEqual(asyncio.current_task().cancelling(), 0)

    async def test_worker_loop_keeps_running_after_a_lost_lease(self):
        rounds = []

        async def worker():
            # The same shape as PosSyncWorker.run_forever: only ordinary errors are caught.
            while len(rounds) < 3:
                try:
                    await self.run_import(Leases(0 if not rounds else None), lambda: asyncio.sleep(0.05))
                    rounds.append("ok")
                except Exception:
                    rounds.append("retry")

        task = asyncio.create_task(worker())
        await asyncio.wait_for(task, timeout=5)
        self.assertFalse(task.cancelled())
        self.assertEqual(rounds, ["retry", "ok", "ok"])

    async def test_lease_lost_after_the_work_finished_does_not_cancel_the_caller(self):
        leases = Leases(0)

        async def busy_without_yielding():
            # Long enough for the renewal to fail, but the cancellation has not been delivered yet when the
            # import body returns.
            await asyncio.sleep(0.02)

        try:
            await self.run_import(leases, busy_without_yielding)
        except HTTPException:
            pass
        await asyncio.sleep(0)  # a leftover cancellation would surface here
        self.assertEqual(asyncio.current_task().cancelling(), 0)

    async def test_a_real_shutdown_still_cancels(self):
        task = asyncio.create_task(self.run_import(Leases(None), lambda: asyncio.sleep(5)))
        await asyncio.sleep(0.01)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task

    async def test_normal_import_releases_the_lease(self):
        leases = Leases(None)
        await self.run_import(leases, lambda: asyncio.sleep(0))
        self.assertEqual(leases.released, 1)


if __name__ == "__main__":
    unittest.main()

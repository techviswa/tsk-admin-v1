"""Updating the server must not log database errors: workers stop before the database closes."""
import asyncio
import os
import unittest
from unittest.mock import patch

with patch.dict(os.environ, {"MONGO_URL": "mongodb://127.0.0.1:27017", "DB_NAME": "admincore_shutdown_tests"}):
    import server


class ShutdownTests(unittest.IsolatedAsyncioTestCase):
    async def test_workers_are_stopped_before_the_database_closes(self):
        order = []

        async def worker():
            try:
                while True:
                    await asyncio.sleep(3600)
            except asyncio.CancelledError:
                order.append("worker stopped")
                raise
        server.start_background(worker())
        await asyncio.sleep(0)
        fake_client = type("FakeClient", (), {"close": lambda self: order.append("database closed")})()
        with patch.object(server, "client", fake_client):
            await server.shutdown_db_client()
        self.assertEqual(order, ["worker stopped", "database closed"])
        self.assertEqual(len(server.BACKGROUND_TASKS), 0)


if __name__ == "__main__":
    unittest.main()

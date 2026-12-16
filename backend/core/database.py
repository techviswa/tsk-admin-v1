"""The MongoDB connection shared by every module."""

import os

import core.config  # noqa: F401  (loads backend/.env before MONGO_URL is read)
from motor.motor_asyncio import AsyncIOMotorClient


# ===== DATABASE =====
mongo_url = os.environ['MONGO_URL']
client = AsyncIOMotorClient(
    mongo_url,
    serverSelectionTimeoutMS=3000,
    connectTimeoutMS=3000,
    socketTimeoutMS=10000,
)
db = client[os.environ['DB_NAME']]

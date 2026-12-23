"""Nightly encrypted backup of the AdminCore database to S3-compatible storage (Google Cloud Storage).

Same provider and approach as the POS backups. Settings (Render environment):
  BACKUP_S3_BUCKET               bucket name, e.g. taskoora-admincore-backups
  BACKUP_S3_ACCESS_KEY_ID        HMAC access key of a service account that may write to that bucket
  BACKUP_S3_SECRET_ACCESS_KEY    its HMAC secret
  BACKUP_ENCRYPTION_KEY          32 random bytes, base64url (keep a copy in the password manager: without it a backup cannot be opened)
  BACKUP_S3_ENDPOINT             optional, default https://storage.googleapis.com
  BACKUP_HOUR                    optional, hour of day in India time to run, default 3
  BACKUP_KEEP_DAYS               optional, older backups are deleted, default 35

File format: b"TSKBK1" + 12-byte nonce + AES-256-GCM( gzip( BSON records ) ). Each record is
{"c": collection, "d": document}. The first record is {"c": "__meta__", "d": {...counts...}}.
After each upload the file is downloaded again, decrypted and counted before it is marked verified.
"""

import asyncio
import base64
import datetime as dt
import gzip
import hashlib
import hmac
import io
import os
import secrets
import urllib.parse
import xml.etree.ElementTree as ET

import bson
import requests
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

MAGIC = b"TSKBK1"
AAD = b"taskoora-admincore-backup"
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
# Short-lived or rebuildable data: skipped to keep backups small. Everything else is included.
SKIPPED_COLLECTIONS = {"login_attempts", "password_resets", "backup_runs"}


class BackupError(Exception):
    pass


def settings(environ=None) -> dict:
    env = os.environ if environ is None else environ
    return {
        "endpoint": (env.get("BACKUP_S3_ENDPOINT", "") or "https://storage.googleapis.com").rstrip("/"),
        "bucket": env.get("BACKUP_S3_BUCKET", "").strip(),
        "access_key": env.get("BACKUP_S3_ACCESS_KEY_ID", "").strip(),
        "secret_key": env.get("BACKUP_S3_SECRET_ACCESS_KEY", "").strip(),
        "region": env.get("BACKUP_S3_REGION", "auto").strip() or "auto",
        "encryption_key": env.get("BACKUP_ENCRYPTION_KEY", "").strip(),
        "prefix": (env.get("BACKUP_PREFIX", "admincore/") or "admincore/"),
        "hour": int(env.get("BACKUP_HOUR", "3") or 3),
        "keep_days": int(env.get("BACKUP_KEEP_DAYS", "35") or 35),
    }


def configured(environ=None) -> bool:
    s = settings(environ)
    return all(s[k] for k in ("bucket", "access_key", "secret_key", "encryption_key"))


def decode_key(value: str) -> bytes:
    try:
        key = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
    except Exception as exc:
        raise BackupError("BACKUP_ENCRYPTION_KEY is not valid base64") from exc
    if len(key) != 32:
        raise BackupError("BACKUP_ENCRYPTION_KEY must be 32 bytes (43 base64 characters)")
    return key


def new_key() -> str:
    return base64.urlsafe_b64encode(secrets.token_bytes(32)).decode().rstrip("=")


# ---- file format -------------------------------------------------------------------------

def pack(collections: dict, key: bytes, meta: dict) -> bytes:
    raw = io.BytesIO()
    with gzip.GzipFile(fileobj=raw, mode="wb", mtime=0) as gz:
        gz.write(bson.encode({"c": "__meta__", "d": meta}))
        for name, docs in collections.items():
            for doc in docs:
                gz.write(bson.encode({"c": name, "d": doc}))
    nonce = secrets.token_bytes(12)
    return MAGIC + nonce + AESGCM(key).encrypt(nonce, raw.getvalue(), AAD)


def unpack(blob: bytes, key: bytes) -> tuple[dict, dict]:
    if not blob.startswith(MAGIC):
        raise BackupError("Not a Taskoora AdminCore backup file")
    nonce, sealed = blob[len(MAGIC):len(MAGIC) + 12], blob[len(MAGIC) + 12:]
    try:
        data = gzip.decompress(AESGCM(key).decrypt(nonce, sealed, AAD))
    except Exception as exc:
        raise BackupError("The backup could not be decrypted (wrong key or damaged file)") from exc
    meta, collections = {}, {}
    for record in bson.decode_all(data):
        if record["c"] == "__meta__":
            meta = record["d"]
        else:
            collections.setdefault(record["c"], []).append(record["d"])
    return meta, collections


# ---- S3-compatible storage (AWS Signature V4, which Google Cloud Storage accepts with HMAC keys) ----

def _sign(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()


def s3_request(s: dict, method: str, key: str = "", body: bytes = b"", query: dict | None = None, now=None) -> requests.Response:
    now = now or dt.datetime.now(dt.timezone.utc)
    amz_date, day = now.strftime("%Y%m%dT%H%M%SZ"), now.strftime("%Y%m%d")
    host = urllib.parse.urlparse(s["endpoint"]).netloc
    path = "/" + urllib.parse.quote(s["bucket"]) + ("/" + urllib.parse.quote(key, safe="/-_.~") if key else "")
    query = query or {}
    canonical_query = "&".join(f"{urllib.parse.quote(k, safe='-_.~')}={urllib.parse.quote(str(v), safe='-_.~')}" for k, v in sorted(query.items()))
    payload_hash = hashlib.sha256(body).hexdigest()
    headers = {"host": host, "x-amz-content-sha256": payload_hash, "x-amz-date": amz_date}
    signed = ";".join(sorted(headers))
    canonical = "\n".join([method, path, canonical_query, "".join(f"{h}:{headers[h]}\n" for h in sorted(headers)), signed, payload_hash])
    scope = f"{day}/{s['region']}/s3/aws4_request"
    to_sign = "\n".join(["AWS4-HMAC-SHA256", amz_date, scope, hashlib.sha256(canonical.encode()).hexdigest()])
    k = _sign(("AWS4" + s["secret_key"]).encode(), day)
    for part in (s["region"], "s3", "aws4_request"):
        k = _sign(k, part)
    signature = hmac.new(k, to_sign.encode(), hashlib.sha256).hexdigest()
    headers["Authorization"] = f"AWS4-HMAC-SHA256 Credential={s['access_key']}/{scope}, SignedHeaders={signed}, Signature={signature}"
    url = s["endpoint"] + path + (f"?{canonical_query}" if canonical_query else "")
    return requests.request(method, url, data=body or None, headers=headers, timeout=120)


def _check(resp: requests.Response, action: str):
    if resp.status_code >= 300:
        code = ""
        try:
            code = ET.fromstring(resp.content).findtext("Code") or ""
        except ET.ParseError:
            pass
        raise BackupError(f"Storage refused to {action} (HTTP {resp.status_code}{' ' + code if code else ''})")


def list_keys(s: dict) -> list[str]:
    keys, token = [], None
    while True:
        query = {"list-type": "2", "prefix": s["prefix"]}
        if token:
            query["continuation-token"] = token
        resp = s3_request(s, "GET", query=query)
        _check(resp, "list backups")
        root = ET.fromstring(resp.content)
        ns = {"s3": root.tag.split("}")[0].strip("{")} if root.tag.startswith("{") else {}
        find = (lambda el, tag: el.findall(f"s3:{tag}", ns)) if ns else (lambda el, tag: el.findall(tag))
        keys += [c.findtext("s3:Key" if ns else "Key", namespaces=ns) for c in find(root, "Contents")]
        token = root.findtext("s3:NextContinuationToken" if ns else "NextContinuationToken", namespaces=ns)
        if not token:
            return [k for k in keys if k]


# ---- one backup run ----------------------------------------------------------------------

async def dump(db) -> tuple[dict, dict]:
    collections, counts = {}, {}
    for name in sorted(await db.list_collection_names()):
        if name in SKIPPED_COLLECTIONS or name.startswith("system."):
            continue
        docs = await db[name].find({}).to_list(None)
        collections[name], counts[name] = docs, len(docs)
    return collections, counts


async def run_backup(db, logger, now=None, environ=None) -> dict:
    s = settings(environ)
    if not configured(environ):
        raise BackupError("Backups are not set up")
    key = decode_key(s["encryption_key"])
    now = now or dt.datetime.now(dt.timezone.utc)
    object_key = f"{s['prefix']}{now.astimezone(IST):%Y-%m-%d}/admincore-{now:%Y%m%dT%H%M%SZ}.tskbk"
    run = {"id": secrets.token_hex(12), "started_at": now.isoformat(), "key": object_key, "status": "running"}
    await db.backup_runs.insert_one(dict(run))
    try:
        collections, counts = await dump(db)
        meta = {"created_at": now.isoformat(), "database": db.name, "counts": counts, "format": 1}
        blob = await asyncio.to_thread(pack, collections, key, meta)
        resp = await asyncio.to_thread(s3_request, s, "PUT", object_key, blob)
        _check(resp, "save the backup")
        # Prove the stored copy can be read back and opened before calling it good.
        fetched = await asyncio.to_thread(s3_request, s, "GET", object_key)
        _check(fetched, "read the backup back")
        stored_meta, stored = await asyncio.to_thread(unpack, fetched.content, key)
        stored_counts = {name: len(docs) for name, docs in stored.items()}
        expected = {name: n for name, n in counts.items() if n}
        if stored_counts != expected or stored_meta.get("counts") != counts:
            raise BackupError("The stored backup does not match what was saved")
        pruned = await asyncio.to_thread(prune, s, now)
        result = {"status": "verified", "finished_at": dt.datetime.now(dt.timezone.utc).isoformat(), "bytes": len(blob),
                  "documents": sum(counts.values()), "collections": len(counts), "pruned": pruned}
        await db.backup_runs.update_one({"id": run["id"]}, {"$set": result})
        logger.info("AdminCore backup verified: %s (%s bytes, %s documents)", object_key, len(blob), result["documents"])
        return {**run, **result}
    except Exception as exc:
        message = str(exc) if isinstance(exc, BackupError) else f"{exc.__class__.__name__}"
        await db.backup_runs.update_one({"id": run["id"]}, {"$set": {"status": "failed", "error": message,
                                        "finished_at": dt.datetime.now(dt.timezone.utc).isoformat()}})
        logger.error("AdminCore backup failed: %s", message)  # error level reaches Sentry
        raise


def prune(s: dict, now) -> int:
    cutoff = (now.astimezone(IST) - dt.timedelta(days=s["keep_days"])).strftime("%Y-%m-%d")
    removed = 0
    for key in list_keys(s):
        day = key[len(s["prefix"]):].split("/", 1)[0]
        if len(day) == 10 and day < cutoff:
            _check(s3_request(s, "DELETE", key), "delete an old backup")
            removed += 1
    return removed


def due(last_success_at: str | None, now, hour: int) -> bool:
    """Once per India-time day, after the chosen hour."""
    local = now.astimezone(IST)
    if local.hour < hour:
        return False
    if not last_success_at:
        return True
    last = dt.datetime.fromisoformat(last_success_at).astimezone(IST)
    return last.date() < local.date()


async def worker(db, logger, interval_seconds: int = 600):
    if not configured():
        logger.warning("AdminCore backups are not set up (BACKUP_S3_* and BACKUP_ENCRYPTION_KEY missing)")
        return
    failures_today = 0
    while True:
        try:
            now = dt.datetime.now(dt.timezone.utc)
            last = await db.backup_runs.find_one({"status": "verified"}, {"_id": 0, "started_at": 1}, sort=[("started_at", -1)])
            if due((last or {}).get("started_at"), now, settings()["hour"]) and failures_today < 3:
                try:
                    await run_backup(db, logger)
                    failures_today = 0
                except Exception:
                    failures_today += 1
            elif now.astimezone(IST).hour < settings()["hour"]:
                failures_today = 0
        except Exception as exc:  # keep the loop alive
            logger.exception("Backup worker error: %s", exc)
        await asyncio.sleep(interval_seconds)


async def status(db) -> dict:
    runs = await db.backup_runs.find({}, {"_id": 0}).sort("started_at", -1).to_list(10)
    last_ok = next((r for r in runs if r.get("status") == "verified"), None)
    if not last_ok:
        last_ok = await db.backup_runs.find_one({"status": "verified"}, {"_id": 0}, sort=[("started_at", -1)])
    return {"configured": configured(), "last_verified": last_ok, "recent": runs}

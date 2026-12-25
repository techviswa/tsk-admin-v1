"""Email (password reset, change, receipts) and nightly encrypted backups."""
import copy
import datetime as dt
import os
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException, Response

from testing_support import patch_shared

with patch.dict(os.environ, {"MONGO_URL": "mongodb://127.0.0.1:27017", "DB_NAME": "admincore_email_tests"}):
    import server
import routes.auth as auth
import backups
import billing_emails
import email_service
from core.security import hash_password, verify_password

SMTP_ENV = {"SMTP_USERNAME": "contact@taskoora.com", "SMTP_PASSWORD": "abcd efgh ijkl mnop", "FRONTEND_URL": "https://admin.example"}


class Coll:
    """Only what these tests need from a Mongo collection."""

    def __init__(self, docs=None):
        self.docs = [dict(d) for d in (docs or [])]

    @staticmethod
    def _ok(doc, query):
        for key, cond in query.items():
            value = doc.get(key)
            if isinstance(cond, dict):
                if "$gte" in cond and not (value is not None and value >= cond["$gte"]):
                    return False
                if "$ne" in cond and value == cond["$ne"]:
                    return False
                if "$in" in cond and value not in cond["$in"]:
                    return False
            elif value != cond:
                return False
        return True

    async def find_one(self, query, projection=None, sort=None):
        found = [d for d in self.docs if self._ok(d, query)]
        return copy.deepcopy(found[0]) if found else None

    async def insert_one(self, doc):
        self.docs.append(dict(doc))

    async def count_documents(self, query):
        return sum(1 for d in self.docs if self._ok(d, query))

    def _apply(self, doc, update):
        if isinstance(update, list):
            # Like MongoDB: inside a pipeline a string starting with "$" is a field path, so a bcrypt
            # hash ("$2b$...") would be looked up as a field and the value lost. Tests must catch that.
            for stage in update:
                for key, value in stage["$set"].items():
                    if isinstance(value, str) and value.startswith("$"):
                        resolved = doc.get(value[1:])
                        if resolved is None:
                            doc.pop(key, None)
                        else:
                            doc[key] = resolved
                    elif isinstance(value, dict):
                        doc[key] = doc.get(key, 0) + 1  # only the token_version bump uses an expression
                    else:
                        doc[key] = value
        else:
            doc.update(update.get("$set", {}))
            for key, step in update.get("$inc", {}).items():
                doc[key] = doc.get(key, 0) + step

    async def update_one(self, query, update, upsert=False):
        for doc in self.docs:
            if self._ok(doc, query):
                self._apply(doc, update)
                return SimpleNamespace(modified_count=1)
        return SimpleNamespace(modified_count=0)

    async def update_many(self, query, update):
        for doc in self.docs:
            if self._ok(doc, query):
                self._apply(doc, update)

    async def delete_many(self, query):
        pass


def request(ip="9.9.9.9"):
    return SimpleNamespace(headers={}, client=SimpleNamespace(host=ip), cookies={})


class PasswordResetTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = SimpleNamespace(users=Coll([{"id": "u1", "email": "owner@cafe.in", "name": "Asha", "status": "active",
                                              "password_hash": hash_password("old-password-1"), "token_version": 2}]),
                                  password_resets=Coll(), login_attempts=Coll())
        self.sent = []

        async def fake_send(to, subject, text, html=None, **_):
            self.sent.append((to, subject, text))
            return True
        self.patches = [patch_shared("db", self.db), patch.dict(os.environ, SMTP_ENV),
                        patch.object(email_service, "send", side_effect=fake_send), patch_shared("create_audit_log", AsyncMock()),
                        # Reset links go out in the background so the reply takes the same time for every email.
                        patch.object(email_service, "send_later", side_effect=lambda to, subject, text, html=None: self.sent.append((to, subject, text)))]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()

    def link_token(self):
        text = self.sent[-1][2]
        return text.split("reset-password?token=")[1].split()[0]

    async def test_same_reply_for_known_and_unknown_emails(self):
        known = await auth.forgot_password(auth.ForgotPasswordRequest(email="Owner@Cafe.in "), request())
        unknown = await auth.forgot_password(auth.ForgotPasswordRequest(email="nobody@cafe.in"), request())
        self.assertEqual(known, unknown)
        self.assertEqual(len(self.sent), 1)
        self.assertTrue(self.sent[0][2].count("https://admin.example/reset-password?token="))
        stored = [d for d in self.db.password_resets.docs if d.get("user_id")][0]
        self.assertNotIn(self.link_token(), str(stored))  # only the hash is stored

    async def test_reset_works_once_and_signs_out_everywhere(self):
        await auth.forgot_password(auth.ForgotPasswordRequest(email="owner@cafe.in"), request())
        token = self.link_token()
        with self.assertRaises(HTTPException):
            await auth.reset_password(auth.ResetPasswordRequest(token=token, password="short"), request())
        await auth.reset_password(auth.ResetPasswordRequest(token=token, password="a-brand-new-pass"), request())
        user = self.db.users.docs[0]
        self.assertTrue(verify_password("a-brand-new-pass", user["password_hash"]))
        self.assertEqual(user["token_version"], 3)
        self.assertTrue(user["password_hash"].startswith("$2"))  # stored, not lost
        with self.assertRaises(HTTPException):
            await auth.reset_password(auth.ResetPasswordRequest(token=token, password="another-new-pass"), request())

    async def test_expired_links_are_refused(self):
        await auth.forgot_password(auth.ForgotPasswordRequest(email="owner@cafe.in"), request())
        token = self.link_token()
        for d in self.db.password_resets.docs:
            d["expires_at"] = "2000-01-01T00:00:00+00:00"
        with self.assertRaises(HTTPException):
            await auth.reset_password(auth.ResetPasswordRequest(token=token, password="a-brand-new-pass"), request())

    async def test_requests_are_rate_limited(self):
        for _ in range(5):
            await auth.forgot_password(auth.ForgotPasswordRequest(email="owner@cafe.in"), request())
        self.assertEqual(len(self.sent), auth.RESET_LIMIT_PER_EMAIL_PER_HOUR)

    async def test_without_email_settings_the_screen_says_so(self):
        with patch.dict(os.environ, {"SMTP_PASSWORD": ""}):
            with self.assertRaises(HTTPException) as caught:
                await auth.forgot_password(auth.ForgotPasswordRequest(email="owner@cafe.in"), request())
        self.assertEqual(caught.exception.status_code, 503)

    async def test_change_password_needs_the_current_one(self):
        user = {"id": "u1", "email": "owner@cafe.in"}
        with patch_shared("get_current_user", AsyncMock(return_value=user)):
            with self.assertRaises(HTTPException) as caught:
                await auth.change_password(auth.ChangePasswordRequest(current_password="wrong", new_password="a-brand-new-pass"), request(), Response())
            self.assertEqual(caught.exception.status_code, 400)
            await auth.change_password(auth.ChangePasswordRequest(current_password="old-password-1", new_password="a-brand-new-pass"), request(), Response())
        self.assertTrue(verify_password("a-brand-new-pass", self.db.users.docs[0]["password_hash"]))
        self.assertEqual(self.db.users.docs[0]["token_version"], 3)


class EmailSettingsTests(unittest.TestCase):
    def test_app_password_spaces_are_ignored_and_reply_goes_to_support(self):
        s = email_service.settings(SMTP_ENV)
        self.assertEqual(s["password"], "abcdefghijklmnop")
        msg = email_service.build_message("a@b.in", "Hi", "text", "<p>x</p>", SMTP_ENV)
        self.assertEqual((msg["From"], msg["Reply-To"]), ("Taskoora <contact@taskoora.com>", "contact@taskoora.com"))
        self.assertFalse(email_service.configured({}))

    def test_receipt_wording(self):
        self.assertEqual(billing_emails.rupees(124990), "₹1,24,990")
        self.assertEqual(billing_emails.rupees(999.5), "₹999.50")
        subject, text, html = billing_emails.receipt_email("Bheemas Cafe", {
            "receipt_number": "TSK/26-27/0001", "plan_slug": "pro", "billing_cycle": "monthly", "amount": 2499,
            "method": "upi", "reference": "UTR1", "paid_on": "2026-12-23T00:00:00+00:00", "period_end": "2027-01-26T00:00:00+00:00"})
        self.assertIn("TSK/26-27/0001", subject)
        for part in ("Growth (monthly)", "₹2,499", "UPI", "26 Jan 2027", "not a tax invoice"):
            self.assertIn(part, text)


class ReceiptEmailTests(unittest.IsolatedAsyncioTestCase):
    async def test_receipt_goes_to_the_owner_and_the_outcome_is_kept(self):
        db = SimpleNamespace(businesses=Coll([{"id": "b1", "name": "Bheemas Cafe", "email": "cafe@x.in"}]),
                             users=Coll([{"id": "u", "email": "owner@x.in", "role": "business_owner", "business_ids": "b1", "status": "active"}]),
                             billing_payments=Coll([{"id": "p1"}]))
        with patch.dict(os.environ, SMTP_ENV), patch.object(email_service, "send", AsyncMock(return_value=True)) as send:
            self.assertTrue(await billing_emails.send_payment_receipt(db, "b1", {"id": "p1", "amount": 999, "plan_slug": "starter"}, SimpleNamespace(warning=print)))
        self.assertEqual(send.await_args.args[0], "owner@x.in")
        self.assertTrue(db.billing_payments.docs[0]["receipt_email"]["sent"])


BACKUP_ENV = {"BACKUP_S3_BUCKET": "bk", "BACKUP_S3_ACCESS_KEY_ID": "id", "BACKUP_S3_SECRET_ACCESS_KEY": "secret",
              "BACKUP_ENCRYPTION_KEY": backups.new_key(), "BACKUP_KEEP_DAYS": "35"}


class FakeStore:
    def __init__(self):
        self.objects = {}

    def __call__(self, s, method, key="", body=b"", query=None, now=None):
        if method == "PUT":
            self.objects[key] = body
            return SimpleNamespace(status_code=200, content=b"")
        if method == "GET" and key:
            return SimpleNamespace(status_code=200, content=self.objects[key])
        if method == "DELETE":
            self.objects.pop(key, None)
            return SimpleNamespace(status_code=204, content=b"")
        keys = "".join(f"<Contents><Key>{k}</Key></Contents>" for k in self.objects)
        return SimpleNamespace(status_code=200, content=f"<ListBucketResult>{keys}</ListBucketResult>".encode())


class BackupTests(unittest.IsolatedAsyncioTestCase):
    def fake_db(self):
        data = {"businesses": [{"id": "b1", "name": "Cafe"}], "users": [{"id": "u1"}, {"id": "u2"}], "login_attempts": [{"x": 1}]}
        runs = Coll()

        class Cursor:
            def __init__(self, docs):
                self.docs = docs

            async def to_list(self, _):
                return [dict(d) for d in self.docs]
        db = SimpleNamespace(name="taskoora_admincore", backup_runs=runs, list_collection_names=AsyncMock(return_value=list(data) + ["backup_runs"]))
        db.__getitem__ = None
        holder = {name: SimpleNamespace(find=lambda q, docs=docs: Cursor(docs)) for name, docs in data.items()}
        return SimpleNamespace(name=db.name, backup_runs=runs, list_collection_names=db.list_collection_names, **holder), holder

    def test_format_round_trip_and_wrong_key(self):
        key = backups.decode_key(backups.new_key())
        blob = backups.pack({"a": [{"x": 1, "when": dt.datetime(2026, 12, 23)}]}, key, {"counts": {"a": 1}})
        meta, cols = backups.unpack(blob, key)
        self.assertEqual((meta["counts"], cols["a"][0]["x"]), ({"a": 1}, 1))
        with self.assertRaises(backups.BackupError):
            backups.unpack(blob, backups.decode_key(backups.new_key()))

    def test_runs_once_a_day_after_the_chosen_hour(self):
        ist = backups.IST
        at = lambda d, h: dt.datetime(2026, 12, d, h, tzinfo=ist)
        self.assertFalse(backups.due(None, at(23, 2), 3))
        self.assertTrue(backups.due(None, at(23, 3), 3))
        self.assertFalse(backups.due(at(23, 3).isoformat(), at(23, 20), 3))
        self.assertTrue(backups.due(at(22, 3).isoformat(), at(23, 4), 3))

    async def test_backup_is_uploaded_read_back_verified_and_old_ones_pruned(self):
        store = FakeStore()
        store.objects["admincore/2026-10-01/old.tskbk"] = b"old"
        db, _ = self.fake_db()

        class Getter(SimpleNamespace):
            def __getitem__(self, name):
                return getattr(self, name)
        db = Getter(**vars(db))
        with patch.dict(os.environ, BACKUP_ENV), patch.object(backups, "s3_request", side_effect=store):
            run = await backups.run_backup(db, SimpleNamespace(info=print, error=print))
        self.assertEqual((run["status"], run["documents"], run["pruned"]), ("verified", 3, 1))
        self.assertNotIn("admincore/2026-10-01/old.tskbk", store.objects)
        meta, cols = backups.unpack(store.objects[run["key"]], backups.decode_key(BACKUP_ENV["BACKUP_ENCRYPTION_KEY"]))
        self.assertNotIn("login_attempts", cols)
        self.assertEqual(len(cols["users"]), 2)
        self.assertEqual(db.backup_runs.docs[0]["status"], "verified")

    async def test_a_damaged_upload_is_marked_failed(self):
        store = FakeStore()
        original = store.__call__

        def corrupt(s, method, key="", body=b"", query=None, now=None):
            return original(s, method, key, body[:-5] if method == "PUT" else body, query)
        db, _ = self.fake_db()

        class Getter(SimpleNamespace):
            def __getitem__(self, name):
                return getattr(self, name)
        db = Getter(**vars(db))
        with patch.dict(os.environ, BACKUP_ENV), patch.object(backups, "s3_request", side_effect=corrupt):
            with self.assertRaises(backups.BackupError):
                await backups.run_backup(db, SimpleNamespace(info=print, error=lambda *a: None))
        self.assertEqual(db.backup_runs.docs[0]["status"], "failed")


if __name__ == "__main__":
    unittest.main()

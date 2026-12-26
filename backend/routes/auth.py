"""Sign in, sign out, refresh, and two-step login (MFA). Mounted at /api/auth."""

import access_policy
import base64
import email_service
import hashlib
import html as html_lib
import os
import secrets
import jwt as pyjwt
import mfa as mfa_lib
import qrcode
from auth_guard import clear_failed_attempts, lockout_seconds_remaining, record_failed_attempt
from bson import ObjectId
from datetime import datetime, timedelta, timezone
from fastapi import APIRouter, HTTPException, Request, Response
from io import BytesIO
from platform_rbac import is_platform_staff, platform_permissions_for
from pymongo.errors import PyMongoError
from typing import Optional
from core.audit import create_audit_log
from core.config import JWT_ALGORITHM, JWT_SECRET, logger
from core.database import db
from core.models import BaseModel, LoginRequest, RegisterRequest
from pydantic import Field
from core.security import DUMMY_PASSWORD_HASH, client_ip_for, cookie_policy, create_access_token, create_mfa_token, create_refresh_token, get_current_user, hash_password, off_loop, platform_mfa_required, self_registration_enabled, session_body, set_auth_cookies, verify_password

auth_router = APIRouter(prefix="/auth", tags=["auth"])

@auth_router.post("/login")
async def login(req: LoginRequest, request: Request, response: Response):
    email = req.email.lower().strip()
    client_ip = client_ip_for(request)
    try:
        wait = await lockout_seconds_remaining(db.login_attempts, email, client_ip)
        if wait > 0:
            raise HTTPException(status_code=429, detail="Too many failed login attempts. Try again later.", headers={"Retry-After": str(wait)})
        user = await db.users.find_one({"email": email})
    except PyMongoError as exc:
        logger.error("Database unavailable during login: %s", exc)
        raise HTTPException(status_code=503, detail="Database is offline. Start MongoDB and try again.")
    # Always run a bcrypt comparison so unknown emails are not distinguishable by timing.
    password_ok = await off_loop(verify_password, req.password, user["password_hash"] if user else DUMMY_PASSWORD_HASH)
    if not user or not password_ok:
        try:
            locked_now = await record_failed_attempt(db.login_attempts, email, client_ip)
            if user:
                await create_audit_log(None, user["id"], email, "login_failed", "auth", None, {"ip": client_ip})
                if locked_now:
                    # Someone is guessing this account's password from many places. Sign-in is paused for
                    # everyone for 15 minutes; the owner is told, and a reset link lets them back in at once.
                    await create_audit_log(None, user["id"], email, "account_locked", "auth", None, {"ip": client_ip})
                    send_security_notice(email, user.get("name"), "account_locked")
        except PyMongoError as exc:
            logger.warning("Could not record failed login: %s", exc)
        raise HTTPException(status_code=401, detail="Invalid email or password")
    if user.get("status", "active") != "active":
        raise HTTPException(status_code=403, detail="User account is disabled")
    if user.get('pos_creation_pending'):
        raise HTTPException(403, {'code': 'ACCOUNT_PROVISIONING_PENDING', 'message': 'This account is waiting for POS provisioning to finish. Ask your administrator to review its sync status.'})
    if await db.user_mfa.find_one({"user_id": user["id"], "enabled": True}, {"_id": 1}):
        # Password alone never yields a session for an MFA-protected account. Throttle counters stay until the code is verified.
        return {"mfa_required": True, "mfa_token": create_mfa_token(user["id"], email)}
    try:
        await clear_failed_attempts(db.login_attempts, email, client_ip)
    except PyMongoError as exc:
        logger.warning("Could not clear failed logins: %s", exc)
    user_id = user["id"]
    token_version = user.get("token_version", 0)
    access = create_access_token(user_id, email, token_version)
    refresh = create_refresh_token(user_id, token_version)
    set_auth_cookies(response, access, refresh)
    try:
        await create_audit_log(None, user_id, email, "login", "auth")
    except PyMongoError as exc:
        logger.warning("Login succeeded but audit log write failed: %s", exc)
    user_payload = {"id": user_id, "email": user["email"], "name": user["name"], "role": user["role"], "business_ids": user.get("business_ids", []), "status": user.get("status", "active"),
                    "platform_permissions": platform_permissions_for(user), "mfa_enabled": False,
                    "mfa_enrollment_required": platform_mfa_required() and is_platform_staff(user)}
    return session_body({**user_payload, "user": user_payload}, access, refresh)

@auth_router.get("/config")
async def auth_config():
    """Non-sensitive switches the login screen needs before anyone is signed in."""
    return {"self_registration": self_registration_enabled(), "mfa_required_for_platform_staff": platform_mfa_required(),
            "password_reset": email_service.configured(),
            # Shown to staff adding a restaurant: is the first payment needed before the POS opens, and the trial fee.
            "payment_before_access": access_policy.enabled(), "trial_access_fee": access_policy.trial_fee()}

@auth_router.post("/register")
async def register(req: RegisterRequest, response: Response):
    if not self_registration_enabled():
        raise HTTPException(status_code=403, detail="Self-registration is disabled. Ask a Taskoora administrator to create your account.")
    if len(req.password) < 10:
        raise HTTPException(status_code=400, detail="Password must be at least 10 characters")
    email = req.email.lower().strip()
    if await db.users.find_one({"email": email}):
        raise HTTPException(status_code=400, detail="Email already registered")
    user_id = str(ObjectId())
    doc = {"id": user_id, "email": email, "password_hash": await off_loop(hash_password, req.password), "name": req.name, "role": "business_owner", "business_ids": [], "status": "active", "created_at": datetime.now(timezone.utc).isoformat(), "updated_at": datetime.now(timezone.utc).isoformat()}
    await db.users.insert_one(doc)
    access = create_access_token(user_id, email)
    refresh = create_refresh_token(user_id)
    set_auth_cookies(response, access, refresh)
    user_payload = {"id": user_id, "email": email, "name": req.name, "role": "business_owner", "business_ids": [], "status": "active", "platform_permissions": [], "mfa_enabled": False, "mfa_enrollment_required": False}
    return session_body({**user_payload, "user": user_payload}, access, refresh)

@auth_router.get("/me")
async def get_me(request: Request):
    user = await get_current_user(request)
    user.pop("token_version", None)
    enrolled = bool(await db.user_mfa.find_one({"user_id": user["id"], "enabled": True}, {"_id": 1}))
    return {**user, "platform_permissions": platform_permissions_for(user), "mfa_enabled": enrolled,
            "mfa_enrollment_required": platform_mfa_required() and is_platform_staff(user) and not enrolled}

@auth_router.post("/logout")
async def logout(request: Request, response: Response):
    # Bumping token_version invalidates every access/refresh token issued so far.
    token = request.cookies.get("access_token") or request.cookies.get("refresh_token")
    if not token and request.headers.get("Authorization", "").lower().startswith("bearer "):
        token = request.headers["Authorization"][7:]
    if token:
        try:
            payload = pyjwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM], options={"verify_exp": False})
            # Only a session token of the current version signs the account out everywhere. Otherwise a
            # half-finished sign-in (password known, no second step) or an old token could keep signing someone out.
            if payload.get("type") in ("access", "refresh") and isinstance(payload.get("sub"), str):
                current = {"$ifNull": ["$token_version", 0]}
                await db.users.update_one({"id": payload["sub"], "$expr": {"$eq": [current, int(payload.get("tv") or 0)]}},
                                          [{"$set": {"token_version": {"$add": [current, 1]}}}])
        except (pyjwt.InvalidTokenError, PyMongoError) as exc:
            logger.warning("Logout could not revoke tokens: %s", exc)
    secure_cookie, same_site = cookie_policy()
    response.delete_cookie("access_token", path="/", secure=secure_cookie, httponly=True, samesite=same_site)
    response.delete_cookie("refresh_token", path="/", secure=secure_cookie, httponly=True, samesite=same_site)
    return {"message": "Logged out"}

@auth_router.post("/refresh")
async def refresh_token(request: Request, response: Response):
    token = request.cookies.get("refresh_token") or request.headers.get("X-Refresh-Token")
    if not token:
        auth_header = request.headers.get("Authorization", "")
        if auth_header.lower().startswith("bearer "):
            token = auth_header[7:]
    if not token:
        raise HTTPException(status_code=401, detail="No refresh token")
    try:
        payload = pyjwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
        if payload.get("type") != "refresh":
            raise HTTPException(status_code=401, detail="Invalid token type")
        user = await db.users.find_one({"id": payload["sub"]}, {"_id": 0})
        if not user:
            raise HTTPException(status_code=401, detail="User not found")
        if user.get('pos_creation_pending'):
            raise HTTPException(403, 'This account is awaiting POS provisioning')
        if user.get("status", "active") != "active":
            raise HTTPException(status_code=403, detail="User account is disabled")
        if payload.get("tv", 0) != user.get("token_version", 0):
            raise HTTPException(status_code=401, detail="Session revoked")
        access = create_access_token(user["id"], user["email"], user.get("token_version", 0))
        refresh = create_refresh_token(user["id"], user.get("token_version", 0))
        set_auth_cookies(response, access, refresh)
        return session_body({"message": "Token refreshed"}, access, refresh)
    except pyjwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Refresh token expired")
    except pyjwt.InvalidTokenError:
        raise HTTPException(status_code=401, detail="Invalid refresh token")

class MfaVerifyRequest(BaseModel):
    mfa_token: str = Field(max_length=2000)
    code: str = Field(max_length=64)

class MfaCode(BaseModel):
    code: str = Field(max_length=64)

class MfaDisable(BaseModel):
    password: str = Field(max_length=200)
    code: str = Field(max_length=64)

class MfaReset(BaseModel):
    reason: str = Field(max_length=500)

SECURITY_NOTICES = {
    "mfa_enabled": ("Two-step login is now on", "Two-step login was turned on for your Taskoora account. From now on you need your authenticator app to sign in."),
    "mfa_disabled": ("Two-step login was turned off", "Two-step login was turned off for your Taskoora account. Only your password is needed to sign in now."),
    "mfa_reset": ("Two-step login was reset", "A Taskoora administrator reset two-step login on your account, for example after a lost phone. You were signed out everywhere; set it up again on the Account security page."),
    "recovery_codes_renewed": ("New recovery codes were made", "New recovery codes were made for your Taskoora account. The old ones no longer work."),
    "password_changed": ("Your password was changed", "The password for your Taskoora account was changed, and other devices were signed out."),
    "account_locked": ("Sign-in to your account is paused for 15 minutes", "There were many wrong password attempts on your Taskoora account, so sign-in is paused for 15 minutes. Your password has not been guessed. If you need to get in sooner, use \"Forgot password?\" on the sign-in page: the emailed link works straight away."),
    "password_reset": ("Your password was reset", "The password for your Taskoora account was reset with an email link, and every device was signed out."),
}


def send_security_notice(email: str, name: str, event: str) -> None:
    """Tell the account owner about a security change, in the background. If it was not them, they can act."""
    if event not in SECURITY_NOTICES or not email_service.configured():
        return
    title, sentence = SECURITY_NOTICES[event]
    when = datetime.now(timezone.utc).astimezone(timezone(timedelta(hours=5, minutes=30))).strftime("%d %b %Y, %I:%M %p IST")
    warning = "If this was not you, reply to this email or call +91 79938 87666 straight away."
    text = f"Hello {name or 'there'},\n\n{sentence}\n\nWhen: {when}\n\n{warning}\n\nTaskoora"
    body = (f"<p>Hello {html_lib.escape(name or 'there')},</p><p>{html_lib.escape(sentence)}</p>"
            f"<p style=\"color:#52525b;font-size:13px\">When: {when}</p><p><b>{html_lib.escape(warning)}</b></p>")
    email_service.send_later(email, f"Taskoora security: {title.lower()}", text, email_service.wrap_html(title, body))


def _mfa_qr_data_uri(uri: str) -> Optional[str]:
    try:
        buffer = BytesIO()
        qrcode.make(uri).save(buffer, format="PNG")
        return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")
    except Exception as exc:  # the manual key still works without the image
        logger.warning("Could not render MFA QR image: %s", exc)
        return None

async def _check_second_factor(user_id: str, code: str) -> bool:
    """Validate a TOTP code (with replay protection) or burn a single-use recovery code."""
    record = await db.user_mfa.find_one({"user_id": user_id, "enabled": True})
    if not record:
        return False
    if mfa_lib.is_totp_shaped(code):
        secret = mfa_lib.decrypt_secret(record.get("secret_enc", ""))
        step = mfa_lib.verify_totp(secret, code, last_step=record.get("last_step")) if secret else None
        if step is None:
            return False
        # Conditional update makes replay protection atomic across concurrent requests.
        claimed = await db.user_mfa.update_one(
            {"user_id": user_id, "$or": [{"last_step": {"$lt": step}}, {"last_step": None}, {"last_step": {"$exists": False}}]},
            {"$set": {"last_step": step}})
        return claimed.modified_count == 1
    remaining = mfa_lib.consume_recovery_code(record.get("recovery_hashes", []), code)
    if remaining is None:
        return False
    claimed = await db.user_mfa.update_one({"user_id": user_id, "recovery_hashes": record.get("recovery_hashes", [])}, {"$set": {"recovery_hashes": remaining}})
    return claimed.modified_count == 1

@auth_router.post("/mfa/verify")
async def mfa_verify(req: MfaVerifyRequest, request: Request, response: Response):
    try:
        payload = pyjwt.decode(req.mfa_token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
    except pyjwt.InvalidTokenError:
        raise HTTPException(status_code=401, detail="Sign-in expired. Enter your password again.")
    if payload.get("type") != "mfa":
        raise HTTPException(status_code=401, detail="Invalid token type")
    user = await db.users.find_one({"id": payload["sub"]}, {"_id": 0, "password_hash": 0})
    if not user or user.get("status", "active") != "active" or user.get('pos_creation_pending'):
        raise HTTPException(status_code=401, detail="Invalid sign-in")
    email, client_ip = user["email"], client_ip_for(request)
    wait = await lockout_seconds_remaining(db.login_attempts, email, client_ip)
    if wait > 0:
        raise HTTPException(status_code=429, detail="Too many failed attempts. Try again later.", headers={"Retry-After": str(wait)})
    if not await _check_second_factor(user["id"], req.code):
        await record_failed_attempt(db.login_attempts, email, client_ip)
        await create_audit_log(None, user["id"], email, "mfa_failed", "auth", None, {"ip": client_ip})
        raise HTTPException(status_code=401, detail="Invalid verification code")
    await clear_failed_attempts(db.login_attempts, email, client_ip)
    token_version = user.get("token_version", 0)
    access = create_access_token(user["id"], email, token_version)
    refresh = create_refresh_token(user["id"], token_version)
    set_auth_cookies(response, access, refresh)
    await create_audit_log(None, user["id"], email, "login", "auth", None, {"mfa": True})
    user_payload = {"id": user["id"], "email": email, "name": user["name"], "role": user["role"], "business_ids": user.get("business_ids", []), "status": user.get("status", "active"),
                    "platform_permissions": platform_permissions_for(user), "mfa_enabled": True, "mfa_enrollment_required": False}
    return session_body({**user_payload, "user": user_payload}, access, refresh)

@auth_router.post("/mfa/setup")
async def mfa_setup(request: Request):
    user = await get_current_user(request)
    if await db.user_mfa.find_one({"user_id": user["id"], "enabled": True}, {"_id": 1}):
        raise HTTPException(status_code=409, detail="Two-factor authentication is already enabled. Disable it first to re-enroll.")
    secret = mfa_lib.generate_secret()
    await db.user_mfa.update_one({"user_id": user["id"]}, {"$set": {"pending_secret_enc": mfa_lib.encrypt_secret(secret), "enabled": False, "updated_at": datetime.now(timezone.utc).isoformat()}}, upsert=True)
    uri = mfa_lib.provisioning_uri(secret, user["email"])
    return {"secret": secret, "otpauth_uri": uri, "qr_data_uri": _mfa_qr_data_uri(uri)}

@auth_router.post("/mfa/enable")
async def mfa_enable(req: MfaCode, request: Request):
    user = await get_current_user(request)
    record = await db.user_mfa.find_one({"user_id": user["id"]})
    secret = mfa_lib.decrypt_secret((record or {}).get("pending_secret_enc", "")) if record and not record.get("enabled") else None
    if not secret:
        raise HTTPException(status_code=409, detail="Start setup first")
    step = mfa_lib.verify_totp(secret, req.code)
    if step is None:
        raise HTTPException(status_code=400, detail="That code is not valid. Check your authenticator app clock and try again.")
    codes, hashes = mfa_lib.new_recovery_codes()
    await db.user_mfa.update_one({"user_id": user["id"]}, {
        "$set": {"enabled": True, "secret_enc": mfa_lib.encrypt_secret(secret), "last_step": step, "recovery_hashes": hashes, "enrolled_at": datetime.now(timezone.utc).isoformat()},
        "$unset": {"pending_secret_enc": ""}})
    await create_audit_log(None, user["id"], user["email"], "mfa_enabled", "auth", user["id"])
    send_security_notice(user["email"], user.get("name"), "mfa_enabled")
    return {"enabled": True, "recovery_codes": codes}


@auth_router.post("/mfa/recovery-codes")
async def mfa_new_recovery_codes(req: MfaCode, request: Request):
    """Replace all recovery codes. Needs a current authenticator (or recovery) code."""
    user = await get_current_user(request)
    client_ip = client_ip_for(request)
    if await lockout_seconds_remaining(db.login_attempts, user["email"], client_ip):
        raise HTTPException(status_code=429, detail="Too many attempts. Try again later.")
    if not await db.user_mfa.find_one({"user_id": user["id"], "enabled": True}, {"_id": 1}):
        raise HTTPException(status_code=409, detail="Two-step login is not on")
    if not await _check_second_factor(user["id"], req.code):
        await record_failed_attempt(db.login_attempts, user["email"], client_ip)
        raise HTTPException(status_code=400, detail="That code is not valid")
    codes, hashes = mfa_lib.new_recovery_codes()
    await db.user_mfa.update_one({"user_id": user["id"], "enabled": True}, {"$set": {"recovery_hashes": hashes}})
    await create_audit_log(None, user["id"], user["email"], "recovery_codes_renewed", "auth", user["id"])
    send_security_notice(user["email"], user.get("name"), "recovery_codes_renewed")
    return {"recovery_codes": codes}

@auth_router.post("/mfa/disable")
async def mfa_disable(req: MfaDisable, request: Request):
    user = await get_current_user(request)
    if is_platform_staff(user) and platform_mfa_required():
        raise HTTPException(status_code=403, detail="Two-factor authentication is mandatory for platform staff")
    # Without this check a stolen session could guess the password here without limit.
    wait = await lockout_seconds_remaining(db.login_attempts, user["email"], client_ip_for(request))
    if wait:
        raise HTTPException(status_code=429, detail=f"Too many attempts. Try again in {max(1, wait // 60)} minutes.")
    stored = await db.users.find_one({"id": user["id"]}, {"_id": 0, "password_hash": 1})
    if not stored or not await off_loop(verify_password, req.password, stored["password_hash"]) or not await _check_second_factor(user["id"], req.code):
        await record_failed_attempt(db.login_attempts, user["email"], client_ip_for(request))
        raise HTTPException(status_code=401, detail="Password or verification code is incorrect")
    await db.user_mfa.delete_one({"user_id": user["id"]})
    await create_audit_log(None, user["id"], user["email"], "mfa_disabled", "auth", user["id"])
    send_security_notice(user["email"], user.get("name"), "mfa_disabled")
    return {"enabled": False}

@auth_router.get("/mfa/status")
async def mfa_status(request: Request):
    user = await get_current_user(request)
    record = await db.user_mfa.find_one({"user_id": user["id"], "enabled": True}, {"_id": 0, "recovery_hashes": 1, "enrolled_at": 1})
    return {"enabled": bool(record), "enrolled_at": (record or {}).get("enrolled_at"), "recovery_codes_remaining": len((record or {}).get("recovery_hashes", [])), "required": platform_mfa_required() and is_platform_staff(user)}


# ---- Passwords: forgot, reset, change -------------------------------------------------------
# A reset link holds a random token; only its SHA-256 is stored, it works once, for 60 minutes.
# Resetting or changing a password signs the account out everywhere else (token_version bump).
# Two-step login still applies after a reset: the reset only replaces the password.


RESET_TTL_MINUTES = 60
RESET_LIMIT_PER_EMAIL_PER_HOUR = 3
RESET_LIMIT_PER_IP_PER_HOUR = 10
MIN_PASSWORD_LENGTH = 10
FORGOT_REPLY = {"message": "If that email belongs to an account, a reset link is on its way. It works for 60 minutes."}


class ForgotPasswordRequest(BaseModel):
    email: str = Field(max_length=254)


class ResetPasswordRequest(BaseModel):
    token: str = Field(max_length=200)
    password: str = Field(max_length=200)


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(max_length=200)
    new_password: str = Field(max_length=200)


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def password_problem(password: str, email: str = "") -> Optional[str]:
    if len(password or "") < MIN_PASSWORD_LENGTH:
        return f"Password must be at least {MIN_PASSWORD_LENGTH} characters"
    if len(password) > 200:
        return "Password is too long"
    if email and password.strip().lower() == email.strip().lower():
        return "Password cannot be your email address"
    return None


def app_url() -> str:
    url = (os.environ.get("FRONTEND_URL", "") or "http://localhost:3000").split(",")[0].strip()
    return url.rstrip("/")


def reset_email(name: str, link: str) -> tuple[str, str, str]:
    subject = "Reset your Taskoora password"
    text = (f"Hello {name or 'there'},\n\nSomeone asked to reset the password for your Taskoora admin account. "
            f"To choose a new password, open this link within 60 minutes:\n\n{link}\n\n"
            "If you did not ask for this, ignore this email. Your password stays the same.\n\nTaskoora\ncontact@taskoora.com")
    body = (f"<p>Hello {html_lib.escape(name or 'there')},</p>"
            "<p>Someone asked to reset the password for your Taskoora admin account. The button works for 60 minutes.</p>"
            f"<p style=\"margin:24px 0\"><a href=\"{html_lib.escape(link)}\" style=\"background:#2563eb;color:#ffffff;padding:12px 20px;border-radius:6px;text-decoration:none;display:inline-block\">Choose a new password</a></p>"
            "<p style=\"font-size:13px;color:#52525b\">If you did not ask for this, ignore this email. Your password stays the same.</p>")
    return subject, text, email_service.wrap_html("Reset your password", body)


@auth_router.post("/forgot-password")
async def forgot_password(req: ForgotPasswordRequest, request: Request):
    """Always gives the same answer, so it cannot be used to find out which emails have accounts."""
    email = (req.email or "").lower().strip()
    if not email or "@" not in email or len(email) > 254:
        raise HTTPException(status_code=400, detail="Enter a valid email address")
    if not email_service.configured():
        raise HTTPException(status_code=503, detail="Password reset by email is not available yet. Ask a Taskoora administrator to reset your password.")
    now = datetime.now(timezone.utc)
    hour_ago = (now - timedelta(hours=1)).isoformat()
    client_ip = client_ip_for(request)
    if await db.password_resets.count_documents({"ip": client_ip, "created_at": {"$gte": hour_ago}}) >= RESET_LIMIT_PER_IP_PER_HOUR:
        return FORGOT_REPLY
    user = await db.users.find_one({"email": email}, {"_id": 0, "id": 1, "name": 1, "email": 1, "status": 1})
    if not user or user.get("status", "active") != "active":  # switched off on either the Team or the Users screen
        await db.password_resets.insert_one({"id": str(ObjectId()), "user_id": None, "ip": client_ip, "created_at": now.isoformat(), "used_at": now.isoformat()})
        return FORGOT_REPLY
    if await db.password_resets.count_documents({"user_id": user["id"], "created_at": {"$gte": hour_ago}}) >= RESET_LIMIT_PER_EMAIL_PER_HOUR:
        return FORGOT_REPLY
    token = secrets.token_urlsafe(32)
    await db.password_resets.insert_one({
        "id": str(ObjectId()), "user_id": user["id"], "token_hash": _token_hash(token), "ip": client_ip,
        "created_at": now.isoformat(), "expires_at": (now + timedelta(minutes=RESET_TTL_MINUTES)).isoformat(), "used_at": None})
    subject, text, html = reset_email(user.get("name", ""), f"{app_url()}/reset-password?token={token}")
    await create_audit_log(None, user["id"], user["email"], "password_reset_requested", "auth", user["id"], {"ip": client_ip})
    # Sent in the background: waiting for the mail server here would make the reply slower for real accounts
    # than for unknown emails, which would reveal who has an account.
    email_service.send_later(user["email"], subject, text, html)
    return FORGOT_REPLY


@auth_router.post("/reset-password")
async def reset_password(req: ResetPasswordRequest, request: Request):
    now = datetime.now(timezone.utc)
    record = await db.password_resets.find_one({"token_hash": _token_hash(req.token or ""), "used_at": None}, {"_id": 0})
    if not record or not record.get("user_id") or record.get("expires_at", "") < now.isoformat():
        raise HTTPException(status_code=400, detail="This reset link has expired or was already used. Ask for a new one.")
    user = await db.users.find_one({"id": record["user_id"]}, {"_id": 0, "id": 1, "email": 1, "name": 1, "status": 1})
    if not user or user.get("status", "active") != "active":  # switched off on either the Team or the Users screen
        raise HTTPException(status_code=400, detail="This reset link has expired or was already used. Ask for a new one.")
    problem = password_problem(req.password, user["email"])
    if problem:
        raise HTTPException(status_code=400, detail=problem)
    claimed = await db.password_resets.update_one({"id": record["id"], "used_at": None}, {"$set": {"used_at": now.isoformat()}})
    if not claimed.modified_count:
        raise HTTPException(status_code=400, detail="This reset link has expired or was already used. Ask for a new one.")
    # A plain update, not a pipeline: in a pipeline a bcrypt hash ("$2b$...") is read as a field name and lost.
    await db.users.update_one({"id": user["id"]}, {
        "$set": {"password_hash": await off_loop(hash_password, req.password), "updated_at": now.isoformat(), "password_changed_at": now.isoformat()},
        "$inc": {"token_version": 1}})
    await db.password_resets.update_many({"user_id": user["id"], "used_at": None}, {"$set": {"used_at": now.isoformat()}})
    await clear_failed_attempts(db.login_attempts, user["email"], client_ip_for(request))
    await create_audit_log(None, user["id"], user["email"], "password_reset", "auth", user["id"], {"ip": client_ip_for(request)})
    if record.get("kind") != "invite":  # choosing a first password after an invitation is not a security change
        send_security_notice(user["email"], user.get("name"), "password_reset")
    return {"message": "Your password has been changed. Sign in with the new password."}


@auth_router.post("/change-password")
async def change_password(req: ChangePasswordRequest, request: Request, response: Response):
    user = await get_current_user(request)
    client_ip = client_ip_for(request)
    wait = await lockout_seconds_remaining(db.login_attempts, user["email"], client_ip)
    if wait:
        raise HTTPException(status_code=429, detail=f"Too many attempts. Try again in {max(1, wait // 60)} minutes.")
    stored = await db.users.find_one({"id": user["id"]}, {"_id": 0, "password_hash": 1})
    if not stored or not await off_loop(verify_password, req.current_password, stored["password_hash"]):
        await record_failed_attempt(db.login_attempts, user["email"], client_ip)
        raise HTTPException(status_code=400, detail="Your current password is incorrect")
    problem = password_problem(req.new_password, user["email"])
    if problem:
        raise HTTPException(status_code=400, detail=problem)
    if await off_loop(verify_password, req.new_password, stored["password_hash"]):
        raise HTTPException(status_code=400, detail="Choose a password different from your current one")
    now = datetime.now(timezone.utc).isoformat()
    await db.users.update_one({"id": user["id"]}, {
        "$set": {"password_hash": await off_loop(hash_password, req.new_password), "updated_at": now, "password_changed_at": now},
        "$inc": {"token_version": 1}})
    # A reset link asked for before this change must not be able to undo it.
    await db.password_resets.update_many({"user_id": user["id"], "used_at": None}, {"$set": {"used_at": now}})
    fresh = await db.users.find_one({"id": user["id"]}, {"_id": 0, "token_version": 1})
    token_version = (fresh or {}).get("token_version", 0)
    # Other devices are signed out; this one gets new tokens so the person stays signed in here.
    access = create_access_token(user["id"], user["email"], token_version)
    refresh = create_refresh_token(user["id"], token_version)
    set_auth_cookies(response, access, refresh)
    await clear_failed_attempts(db.login_attempts, user["email"], client_ip)
    await create_audit_log(None, user["id"], user["email"], "password_changed", "auth", user["id"], {"ip": client_ip})
    send_security_notice(user["email"], user.get("name"), "password_changed")
    return session_body({"message": "Password changed. Other devices have been signed out."}, access, refresh)

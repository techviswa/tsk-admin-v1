"""Sign in, sign out, refresh, and two-step login (MFA). Mounted at /api/auth."""

import base64
import jwt as pyjwt
import mfa as mfa_lib
import qrcode
from auth_guard import clear_failed_attempts, lockout_seconds_remaining, record_failed_attempt
from bson import ObjectId
from datetime import datetime, timezone
from fastapi import APIRouter, HTTPException, Request, Response
from io import BytesIO
from platform_rbac import is_platform_staff, platform_permissions_for
from pymongo.errors import PyMongoError
from typing import Optional
from core.audit import create_audit_log
from core.config import JWT_ALGORITHM, JWT_SECRET, logger
from core.database import db
from core.models import BaseModel, LoginRequest, RegisterRequest
from core.security import DUMMY_PASSWORD_HASH, client_ip_for, cookie_policy, create_access_token, create_mfa_token, create_refresh_token, get_current_user, hash_password, platform_mfa_required, self_registration_enabled, session_body, set_auth_cookies, verify_password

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
    password_ok = verify_password(req.password, user["password_hash"] if user else DUMMY_PASSWORD_HASH)
    if not user or not password_ok:
        try:
            await record_failed_attempt(db.login_attempts, email, client_ip)
            if user:
                await create_audit_log(None, user["id"], email, "login_failed", "auth", None, {"ip": client_ip})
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
    return {"self_registration": self_registration_enabled(), "mfa_required_for_platform_staff": platform_mfa_required()}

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
    doc = {"id": user_id, "email": email, "password_hash": hash_password(req.password), "name": req.name, "role": "business_owner", "business_ids": [], "status": "active", "created_at": datetime.now(timezone.utc).isoformat(), "updated_at": datetime.now(timezone.utc).isoformat()}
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
            await db.users.update_one({"id": payload.get("sub")}, [{"$set": {"token_version": {"$add": [{"$ifNull": ["$token_version", 0]}, 1]}}}])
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
    mfa_token: str
    code: str

class MfaCode(BaseModel):
    code: str

class MfaDisable(BaseModel):
    password: str
    code: str

class MfaReset(BaseModel):
    reason: str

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
    return {"enabled": True, "recovery_codes": codes}

@auth_router.post("/mfa/disable")
async def mfa_disable(req: MfaDisable, request: Request):
    user = await get_current_user(request)
    if is_platform_staff(user) and platform_mfa_required():
        raise HTTPException(status_code=403, detail="Two-factor authentication is mandatory for platform staff")
    stored = await db.users.find_one({"id": user["id"]}, {"_id": 0, "password_hash": 1})
    if not stored or not verify_password(req.password, stored["password_hash"]) or not await _check_second_factor(user["id"], req.code):
        await record_failed_attempt(db.login_attempts, user["email"], client_ip_for(request))
        raise HTTPException(status_code=401, detail="Password or verification code is incorrect")
    await db.user_mfa.delete_one({"user_id": user["id"]})
    await create_audit_log(None, user["id"], user["email"], "mfa_disabled", "auth", user["id"])
    return {"enabled": False}

@auth_router.get("/mfa/status")
async def mfa_status(request: Request):
    user = await get_current_user(request)
    record = await db.user_mfa.find_one({"user_id": user["id"], "enabled": True}, {"_id": 0, "recovery_hashes": 1, "enrolled_at": 1})
    return {"enabled": bool(record), "enrolled_at": (record or {}).get("enrolled_at"), "recovery_codes_remaining": len((record or {}).get("recovery_hashes", [])), "required": platform_mfa_required() and is_platform_staff(user)}

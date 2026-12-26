"""Passwords, tokens, cookies, the signed-in user and access checks."""

import asyncio
import bcrypt
import jwt as pyjwt
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from fastapi import HTTPException, Request, Response
from platform_rbac import can_assign_role, has_platform_permission, is_platform_staff
from pos_access import management_role, membership as pos_membership, tenant_read_scope
from typing import Optional
from core.config import JWT_ALGORITHM, JWT_SECRET, PRODUCTION_CONFIG_STATUS
from core.database import db

def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")

def verify_password(plain: str, hashed: str) -> bool:
    return bcrypt.checkpw(plain.encode("utf-8"), hashed.encode("utf-8"))

# Checking or making a password hash takes about a quarter of a second of pure computing. Done directly in a
# request it would stop the server answering anyone else for that time, so a burst of sign-in attempts could
# freeze the whole console. A small separate pool keeps that work off the main loop and caps how much runs at once.
_PASSWORD_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="password")

async def off_loop(function, *args):
    return await asyncio.get_running_loop().run_in_executor(_PASSWORD_POOL, function, *args)

def create_access_token(user_id: str, email: str, token_version: int = 0) -> str:
    payload = {"sub": user_id, "email": email, "tv": token_version, "exp": datetime.now(timezone.utc) + timedelta(hours=1), "type": "access"}
    return pyjwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)

def create_mfa_token(user_id: str, email: str) -> str:
    """Short-lived proof that the password step succeeded. It is not usable as an access or refresh token."""
    payload = {"sub": user_id, "email": email, "exp": datetime.now(timezone.utc) + timedelta(minutes=5), "type": "mfa"}
    return pyjwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)

def platform_mfa_required() -> bool:
    return os.environ.get("REQUIRE_PLATFORM_MFA", "false").strip().lower() == "true"

def create_refresh_token(user_id: str, token_version: int = 0) -> str:
    payload = {"sub": user_id, "tv": token_version, "exp": datetime.now(timezone.utc) + timedelta(days=7), "type": "refresh"}
    return pyjwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)

def cookie_policy():
    frontend_url = os.environ.get("FRONTEND_URL", "")
    secure_cookie = os.environ.get("COOKIE_SECURE", "").lower() == "true" or frontend_url.startswith("https://")
    # "none" keeps a cross-site frontend (different domain than the API) working; a same-site or proxied frontend
    # should set COOKIE_SAMESITE=lax. Unsafe requests are additionally protected by the CSRF header check.
    same_site = (os.environ.get("COOKIE_SAMESITE") or ("none" if secure_cookie else "lax")).lower()
    if same_site == "none" and not secure_cookie:
        same_site = "lax"
    return secure_cookie, same_site

def tokens_in_body() -> bool:
    """Sessions live in httpOnly cookies. Tokens are only echoed in JSON for explicit non-browser integrations."""
    return os.environ.get("EXPOSE_TOKENS_IN_BODY", "false").strip().lower() == "true"

def session_body(payload: dict, access: str, refresh: Optional[str]) -> dict:
    if tokens_in_body():
        return {**payload, "access_token": access, "refresh_token": refresh}
    return payload

def set_auth_cookies(response: Response, access: str, refresh: Optional[str] = None):
    secure_cookie, same_site = cookie_policy()
    response.set_cookie("access_token", access, httponly=True, secure=secure_cookie, samesite=same_site, max_age=3600, path="/")
    if refresh:
        response.set_cookie("refresh_token", refresh, httponly=True, secure=secure_cookie, samesite=same_site, max_age=604800, path="/")

DUMMY_PASSWORD_HASH = bcrypt.hashpw(b"not-a-real-password", bcrypt.gensalt()).decode("utf-8")

def self_registration_enabled() -> bool:
    flag = os.environ.get("ALLOW_SELF_REGISTRATION")
    if flag is not None and flag.strip() != "":
        return flag.strip().lower() == "true"
    return not PRODUCTION_CONFIG_STATUS.get("production", False)

def _trusts_proxy_headers() -> bool:
    default_trust = "true" if PRODUCTION_CONFIG_STATUS.get("production") else "false"
    return os.environ.get("TRUST_PROXY_HEADERS", default_trust).lower() == "true"

def _forwarded_chain(request: Request) -> list:
    if not _trusts_proxy_headers():
        return []
    return [part.strip()[:64] for part in request.headers.get("x-forwarded-for", "").split(",") if part.strip()]

def client_ip_for(request: Request) -> str:
    """The visitor's address as the website reports it (first entry). Correct for everyone using
    admin.taskoora.com, but a request sent straight to the server address can put anything here, so limits
    that must not be dodged also use network_key_for()."""
    chain = _forwarded_chain(request)
    if chain:
        return chain[0]
    return request.client.host if request.client else "unknown"

def network_key_for(request: Request) -> str:
    """The address that connected to our hosting, as the hosting itself reports it. It cannot be forged by the
    sender. Many visitors can share it (everyone arriving through the website does), so it only suits generous
    ceilings. Render's network sets CF-Connecting-IP and overwrites any copy the sender supplied; the last
    X-Forwarded-For entry is not usable there because it is an internal address that changes per request."""
    if not _trusts_proxy_headers():
        return request.client.host if request.client else "unknown"
    for header in ("cf-connecting-ip", "true-client-ip"):
        value = request.headers.get(header, "").strip()[:64]
        if value:
            return value
    chain = _forwarded_chain(request)
    if chain:
        return chain[-1]
    return request.client.host if request.client else "unknown"

async def get_current_user(request: Request) -> dict:
    token = request.cookies.get("access_token")
    if not token:
        auth_header = request.headers.get("Authorization", "")
        if auth_header.lower().startswith("bearer "):
            token = auth_header[7:]
    if not token:
        raise HTTPException(status_code=401, detail="Not authenticated")
    try:
        payload = pyjwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
        if payload.get("type") != "access":
            raise HTTPException(status_code=401, detail="Invalid token type")
        user = await db.users.find_one({"id": payload["sub"]}, {"_id": 0, "password_hash": 0})
        if not user:
            raise HTTPException(status_code=401, detail="User not found")
        if user.get("status", "active") != "active":
            raise HTTPException(status_code=403, detail="User account is disabled")
        if user.get('pos_creation_pending'):
            raise HTTPException(403, {'code': 'ACCOUNT_PROVISIONING_PENDING', 'message': 'This account is waiting for POS provisioning to finish. Ask your administrator to review its sync status.'})
        if payload.get("tv", 0) != user.get("token_version", 0):
            raise HTTPException(status_code=401, detail="Session revoked")
        path = getattr(getattr(request, "url", None), "path", "")
        if platform_mfa_required() and is_platform_staff(user) and not path.startswith("/api/auth/"):
            if not await db.user_mfa.find_one({"user_id": user["id"], "enabled": True}, {"_id": 1}):
                raise HTTPException(status_code=403, detail={"code": "MFA_ENROLLMENT_REQUIRED", "message": "Set up two-factor authentication to continue."})
        return user
    except pyjwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Token expired")
    except pyjwt.InvalidTokenError:
        raise HTTPException(status_code=401, detail="Invalid token")

async def validate_business_access(user: dict, business_id: Optional[str]) -> Optional[dict]:
    if not business_id:
        return None
    business = await db.businesses.find_one({"id": business_id}, {"_id": 0})
    if not business:
        raise HTTPException(status_code=404, detail="Business not found")
    if not is_platform_staff(user):
        if business_id not in user.get("business_ids", []):
            raise HTTPException(status_code=403, detail="Business access denied")
        if business.get("status") == "suspended":
            raise HTTPException(status_code=403, detail={"code": "BUSINESS_SUSPENDED", "message": "This business is suspended. Contact Taskoora support."})
        if pos_membership(user, business_id).get("status") in {"inactive", "disabled"}:
            raise HTTPException(403, "This business membership is inactive")
    return business


async def require_business_management(user, business_id, *, owner_only=False, target_role=None):
    business = await validate_business_access(user, business_id)
    if is_platform_staff(user):
        return
    role = management_role(user, business_id, local_owner=(business or {}).get("owner_id") == user.get("id"))
    if owner_only and role != "business_owner":
        raise HTTPException(403, "Business owner authority is required in this business")
    if target_role and not can_assign_role({"role": role}, target_role):
        raise HTTPException(403, "Your role in this business cannot grant the requested role")

async def require_business_admin_scope(user, business_id, *, permission, owner_only=False):
    """Control-plane authority must be checked in the selected membership."""
    business = await validate_business_access(user, business_id)
    if is_platform_staff(user):
        require_platform_permission(user, permission)
    else:
        await require_business_management(user, business_id, owner_only=owner_only)
        tenant_read_scope(user, business_id, "settings",
                          local_owner=(business or {}).get("owner_id") == user.get("id"),
                          connected=bool((business or {}).get("pos_external_id")))
    return business

def require_record_owner_candidate(user, permission):
    """Reject callers without any owner authority before looking up an opaque ID."""
    if is_platform_staff(user):
        require_platform_permission(user, permission)
        return
    for target in user.get("business_ids", []):
        member = pos_membership(user, target)
        if member.get("role") in {"business_owner", "owner"} and member.get("status", "active") not in {"inactive", "disabled"}:
            return
    raise HTTPException(403, "Business owner authority is required")

def require_platform_permission(user: dict, permission: str):
    """Platform-level actions are authorised by permission, never by tenant role."""
    if not has_platform_permission(user, permission):
        raise HTTPException(status_code=403, detail="Insufficient platform permissions")

def require_roles(user: dict, *roles: str):
    if user.get("role") not in roles:
        raise HTTPException(status_code=403, detail="Insufficient permissions")

def require_reason(reason: Optional[str], minimum: int = 5) -> str:
    reason = (reason or "").strip()
    if len(reason) < minimum:
        raise HTTPException(status_code=400, detail=f"A reason of at least {minimum} characters is required for this action")
    return reason

async def validate_business_access_many(user: dict, business_ids: list[str]):
    for business_id in list(dict.fromkeys(business_ids or [])):
        await validate_business_access(user, business_id)

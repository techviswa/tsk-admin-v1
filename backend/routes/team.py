"""Taskoora's own team (platform staff). Super admins only. Mounted at /api/team.

People are invited by email and choose their own password through a one-time link, so nobody
types or shares passwords. Switching someone off signs them out everywhere at once. The last
active Super admin can never be demoted or switched off, so the company cannot lock itself out.
"""

import html as html_lib
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional

from bson import ObjectId
from fastapi import APIRouter, HTTPException, Request

import email_service
from core.audit import create_audit_log
from core.database import db
from core.models import BaseModel
from core.security import get_current_user, hash_password, require_roles
from platform_rbac import PLATFORM_ROLES
from routes.auth import _token_hash, app_url

team_router = APIRouter(prefix="/team", tags=["team"])

SUPER_ADMIN = "platform_admin"
INVITE_TTL_DAYS = 7
RESENDS_PER_HOUR = 5
ROLE_WORDS = {
    "platform_admin": "Super admin", "platform_operations": "Operations", "platform_finance": "Finance",
    "platform_security": "Security", "platform_auditor": "Auditor (read-only)",
}


class TeamInvite(BaseModel):
    name: str
    email: str
    role: str


class TeamUpdate(BaseModel):
    role: Optional[str] = None
    status: Optional[str] = None


async def _super_admin(request: Request) -> dict:
    user = await get_current_user(request)
    require_roles(user, SUPER_ADMIN)
    return user


def _clean_role(role: str) -> str:
    role = (role or "").strip()
    if role not in PLATFORM_ROLES:
        raise HTTPException(400, f"Choose one of: {', '.join(ROLE_WORDS[r] for r in ROLE_WORDS)}")
    return role


def invite_email(name: str, inviter: str, role: str, link: str) -> tuple[str, str, str]:
    role_word = ROLE_WORDS.get(role, role)
    subject = "You're invited to the Taskoora admin panel"
    text = (f"Hello {name},\n\n{inviter} has added you to the Taskoora admin panel as {role_word}.\n\n"
            f"Choose your password here (the link works for {INVITE_TTL_DAYS} days):\n{link}\n\n"
            f"Then sign in at {app_url()}/login with this email address.\n\nTaskoora")
    body = (f"<p>Hello {html_lib.escape(name)},</p>"
            f"<p>{html_lib.escape(inviter)} has added you to the Taskoora admin panel as <b>{html_lib.escape(role_word)}</b>.</p>"
            f"<p style=\"margin:24px 0\"><a href=\"{html_lib.escape(link)}\" style=\"background:#2563eb;color:#ffffff;padding:12px 20px;border-radius:6px;text-decoration:none;display:inline-block\">Choose your password</a></p>"
            f"<p style=\"font-size:13px;color:#52525b\">The button works for {INVITE_TTL_DAYS} days. Afterwards, sign in at "
            f"{html_lib.escape(app_url())} with this email address.</p>")
    return subject, text, email_service.wrap_html("Welcome to Taskoora", body)


async def _send_invite(member: dict, inviter: dict) -> bool:
    now = datetime.now(timezone.utc)
    token = secrets.token_urlsafe(32)
    await db.password_resets.insert_one({
        "id": str(ObjectId()), "user_id": member["id"], "token_hash": _token_hash(token), "kind": "invite",
        "ip": "invite", "created_at": now.isoformat(), "expires_at": (now + timedelta(days=INVITE_TTL_DAYS)).isoformat(), "used_at": None})
    subject, text, html = invite_email(member["name"], inviter.get("name") or inviter["email"], member["role"], f"{app_url()}/reset-password?token={token}")
    return await email_service.send(member["email"], subject, text, html)


async def _other_active_super_admins(exclude_id: str) -> int:
    return await db.users.count_documents({"role": SUPER_ADMIN, "status": {"$nin": ["disabled", "inactive"]}, "id": {"$ne": exclude_id}})


@team_router.get("")
async def list_team(request: Request):
    await _super_admin(request)
    members = await db.users.find({"role": {"$in": list(PLATFORM_ROLES)}},
                                  {"_id": 0, "password_hash": 0, "token_version": 0}).to_list(500)
    ids = [m["id"] for m in members]
    mfa_on = {row["user_id"] for row in await db.user_mfa.find({"user_id": {"$in": ids}, "enabled": True}, {"_id": 0, "user_id": 1}).to_list(500)}
    for m in members:
        m["role_label"] = ROLE_WORDS.get(m.get("role"), m.get("role"))
        m["mfa_enabled"] = m["id"] in mfa_on
        m["invite_pending"] = bool(m.get("invited_at")) and not m.get("password_changed_at")
        m["status"] = m.get("status") or "active"
    members.sort(key=lambda m: (m["status"] == "disabled", m.get("name", "").lower()))
    return {"members": members, "roles": [{"value": k, "label": v} for k, v in ROLE_WORDS.items()],
            "email_ready": email_service.configured()}


@team_router.post("")
async def invite_member(data: TeamInvite, request: Request):
    actor = await _super_admin(request)
    if not email_service.configured():
        raise HTTPException(409, "Email is not set up, so the invitation cannot be sent.")
    name = (data.name or "").strip()
    email = (data.email or "").strip().lower()
    if not name or len(name) > 100:
        raise HTTPException(400, "Enter the person's name")
    if "@" not in email or "." not in email.split("@")[-1] or len(email) > 254 or " " in email:
        raise HTTPException(400, "Enter a valid email address")
    role = _clean_role(data.role)
    if await db.users.find_one({"email": email}, {"_id": 1}):
        raise HTTPException(409, "Someone with this email already has an account")
    now = datetime.now(timezone.utc).isoformat()
    member = {"id": str(ObjectId()), "email": email, "name": name, "role": role, "business_ids": [], "status": "active",
              # Unusable until the person opens the invitation and chooses their own password.
              "password_hash": hash_password(secrets.token_urlsafe(32)),
              "invited_at": now, "invited_by": actor["id"], "created_at": now, "updated_at": now}
    await db.users.insert_one(dict(member))
    sent = await _send_invite(member, actor)
    await create_audit_log(None, actor["id"], actor["email"], "team_member_invited", "user", member["id"], {"email": email, "role": role, "email_sent": sent})
    member.pop("password_hash", None)
    return {"member": {**member, "role_label": ROLE_WORDS[role], "invite_pending": True, "mfa_enabled": False}, "email_sent": sent}


@team_router.patch("/{member_id}")
async def update_member(member_id: str, data: TeamUpdate, request: Request):
    actor = await _super_admin(request)
    member = await db.users.find_one({"id": member_id, "role": {"$in": list(PLATFORM_ROLES)}}, {"_id": 0, "password_hash": 0})
    if not member:
        raise HTTPException(404, "Team member not found")
    if member_id == actor["id"]:
        raise HTTPException(400, "You cannot change your own role or switch off your own access")
    changes = {}
    if data.role is not None and data.role != member.get("role"):
        changes["role"] = _clean_role(data.role)
    if data.status is not None and data.status != (member.get("status") or "active"):
        if data.status not in ("active", "disabled"):
            raise HTTPException(400, "status must be active or disabled")
        changes["status"] = data.status
    if not changes:
        return {"member": member}
    losing_super_admin = member.get("role") == SUPER_ADMIN and (changes.get("role", SUPER_ADMIN) != SUPER_ADMIN or changes.get("status") == "disabled")
    if losing_super_admin and not await _other_active_super_admins(member_id):
        raise HTTPException(409, "This is the only active Super admin. Make someone else Super admin first.")
    update = {"$set": {**changes, "updated_at": datetime.now(timezone.utc).isoformat()}}
    if changes.get("status") == "disabled" or "role" in changes:
        update["$inc"] = {"token_version": 1}  # sign them out now; a new role applies from their next sign-in
    await db.users.update_one({"id": member_id}, update)
    await create_audit_log(None, actor["id"], actor["email"], "team_member_updated", "user", member_id,
                           {"email": member["email"], "from": {k: member.get(k) for k in changes}, "to": changes})
    updated = await db.users.find_one({"id": member_id}, {"_id": 0, "password_hash": 0, "token_version": 0})
    return {"member": {**updated, "role_label": ROLE_WORDS.get(updated.get("role"))}}


@team_router.post("/{member_id}/send-link")
async def send_password_link(member_id: str, request: Request):
    """Resend an invitation, or send a 'choose a new password' link to someone who is locked out."""
    actor = await _super_admin(request)
    if not email_service.configured():
        raise HTTPException(409, "Email is not set up, so the link cannot be sent.")
    member = await db.users.find_one({"id": member_id, "role": {"$in": list(PLATFORM_ROLES)}}, {"_id": 0, "password_hash": 0})
    if not member:
        raise HTTPException(404, "Team member not found")
    if member.get("status") == "disabled":
        raise HTTPException(409, "Switch this person's access back on first")
    hour_ago = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    if await db.password_resets.count_documents({"user_id": member_id, "created_at": {"$gte": hour_ago}}) >= RESENDS_PER_HOUR:
        raise HTTPException(429, "Too many links sent in the last hour. Try again later.")
    sent = await _send_invite(member, actor)
    if not sent:
        raise HTTPException(502, "The email could not be sent. Try again in a few minutes.")
    await create_audit_log(None, actor["id"], actor["email"], "team_member_link_sent", "user", member_id, {"email": member["email"]})
    return {"sent_to": member["email"]}

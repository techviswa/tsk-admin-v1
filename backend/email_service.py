"""Sending email through Taskoora's Google Workspace (or any SMTP server).

Settings (Render environment):
  SMTP_USERNAME   the Workspace mailbox that signs in, e.g. contact@taskoora.com
  SMTP_PASSWORD   a Google "app password" for that mailbox (not its normal password)
  EMAIL_FROM      optional sender address, defaults to SMTP_USERNAME (must be that mailbox or one of its aliases)
  EMAIL_FROM_NAME optional, defaults to "Taskoora"
  SMTP_HOST / SMTP_PORT optional, default smtp.gmail.com:587 (STARTTLS)

When the username or password is missing, nothing is sent and callers get False, so the
rest of the app keeps working before email is set up.
"""

import asyncio
import os
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr, make_msgid

from core.config import logger


def settings(environ=None) -> dict:
    env = os.environ if environ is None else environ
    username = env.get("SMTP_USERNAME", "").strip()
    return {
        "host": env.get("SMTP_HOST", "smtp.gmail.com").strip() or "smtp.gmail.com",
        "port": int(env.get("SMTP_PORT", "587") or 587),
        "username": username,
        "password": env.get("SMTP_PASSWORD", "").replace(" ", ""),  # Google shows app passwords in groups of four
        "sender": env.get("EMAIL_FROM", "").strip() or username,
        "sender_name": env.get("EMAIL_FROM_NAME", "Taskoora").strip() or "Taskoora",
        "reply_to": env.get("EMAIL_REPLY_TO", "contact@taskoora.com").strip(),
    }


def configured(environ=None) -> bool:
    s = settings(environ)
    return bool(s["username"] and s["password"] and s["sender"])


def build_message(to: str, subject: str, text: str, html: str | None = None, environ=None) -> EmailMessage:
    s = settings(environ)
    msg = EmailMessage()
    msg["From"] = formataddr((s["sender_name"], s["sender"]))
    msg["To"] = to
    msg["Subject"] = subject
    if s["reply_to"]:
        msg["Reply-To"] = s["reply_to"]
    msg["Message-ID"] = make_msgid(domain=s["sender"].split("@")[-1] or None)
    msg.set_content(text)
    if html:
        msg.add_alternative(html, subtype="html")
    return msg


def _send_blocking(msg: EmailMessage, s: dict) -> None:
    context = ssl.create_default_context()
    if s["port"] == 465:
        with smtplib.SMTP_SSL(s["host"], s["port"], timeout=20, context=context) as smtp:
            smtp.login(s["username"], s["password"])
            smtp.send_message(msg)
        return
    with smtplib.SMTP(s["host"], s["port"], timeout=20) as smtp:
        smtp.starttls(context=context)
        smtp.login(s["username"], s["password"])
        smtp.send_message(msg)


async def send(to: str, subject: str, text: str, html: str | None = None, *, raise_errors: bool = False) -> bool:
    """Send one email. Returns True when the mail server accepted it."""
    if not configured():
        logger.info("Email not sent (email is not set up): %s", subject)
        if raise_errors:
            raise RuntimeError("Email is not set up yet")
        return False
    s = settings()
    msg = build_message(to, subject, text, html)
    try:
        await asyncio.to_thread(_send_blocking, msg, s)
        logger.info("Email sent: %s", subject)
        return True
    except Exception as exc:
        logger.exception("Email failed (%s): %s", subject, exc.__class__.__name__)
        if raise_errors:
            raise
        return False


_background = set()


def send_later(to: str, subject: str, text: str, html: str | None = None) -> None:
    """Send without making the person wait. A reference is kept until it finishes: asyncio only holds
    weak references to tasks, so an unreferenced task can disappear before the email goes out."""
    task = asyncio.create_task(send(to, subject, text, html))
    _background.add(task)
    task.add_done_callback(_background.discard)


def keep_until_done(coro) -> None:
    task = asyncio.create_task(coro)
    _background.add(task)
    task.add_done_callback(_background.discard)


def wrap_html(title: str, body_html: str) -> str:
    """A plain, readable layout that works in every mail app."""
    return (
        "<!doctype html><html><body style=\"margin:0;padding:24px;background:#f4f4f5;font-family:Arial,Helvetica,sans-serif;color:#18181b\">"
        "<div style=\"max-width:520px;margin:0 auto;background:#ffffff;border:1px solid #e4e4e7;border-radius:8px;padding:28px\">"
        "<p style=\"margin:0 0 20px;font-weight:bold;font-size:18px\">Taskoora</p>"
        f"<h1 style=\"margin:0 0 16px;font-size:20px\">{title}</h1>{body_html}"
        "<p style=\"margin:28px 0 0;font-size:12px;color:#71717a\">Need help? contact@taskoora.com &middot; +91 79938 87666</p>"
        "</div></body></html>"
    )

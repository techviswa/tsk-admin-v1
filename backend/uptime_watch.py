"""AdminCore watches the POS: every 5 minutes it checks the POS server and website.

After 3 failed checks in a row it emails ONE "down" alert; when the site answers again it
emails ONE "back up" note with how long it was down. No repeats while it stays down.
State lives in MongoDB (uptime_monitors), so a restart or a second server copy during an
update does not send duplicates: the alert is claimed with a conditional update first.

Settings (optional, Render environment):
  UPTIME_TARGETS         comma-separated "Name|URL" pairs; default: the POS server and the POS website
  UPTIME_ALERT_EMAIL     who gets the alerts; default: SMTP_USERNAME (the founder mailbox)
  UPTIME_INTERVAL_SECONDS default 300; UPTIME_FAILURES_BEFORE_ALERT default 3
"""

import asyncio
import os
from datetime import datetime, timedelta, timezone

import requests

import email_service

DEFAULT_TARGETS = "POS server|https://api.taskoora.com/health/ready,POS website|https://pos.taskoora.com/"
TIMEOUT_SECONDS = 20


def targets(environ=None) -> list[tuple[str, str]]:
    env = os.environ if environ is None else environ
    pairs = []
    for item in (env.get("UPTIME_TARGETS") or DEFAULT_TARGETS).split(","):
        name, _, url = item.strip().partition("|")
        if url.startswith("https://") or url.startswith("http://"):
            pairs.append((name.strip() or url, url.strip()))
    return pairs


def alert_address(environ=None) -> str:
    env = os.environ if environ is None else environ
    return (env.get("UPTIME_ALERT_EMAIL") or env.get("SMTP_USERNAME") or "").strip()


def check(url: str) -> tuple[bool, str]:
    """Up means an answer below 400 within 20 seconds."""
    try:
        resp = requests.get(url, timeout=TIMEOUT_SECONDS, headers={"User-Agent": "Taskoora-AdminCore-uptime/1"}, allow_redirects=True)
    except requests.RequestException as exc:
        return False, exc.__class__.__name__
    if resp.status_code >= 400:
        return False, f"HTTP {resp.status_code}"
    return True, f"HTTP {resp.status_code}"


def _ist(iso: str) -> str:
    when = datetime.fromisoformat(iso).astimezone(timezone(timedelta(hours=5, minutes=30)))
    return when.strftime("%d %b %Y, %I:%M %p IST")


def _duration(start_iso: str, end: datetime) -> str:
    minutes = max(1, int((end - datetime.fromisoformat(start_iso)).total_seconds() // 60))
    hours, minutes = divmod(minutes, 60)
    return f"{hours} h {minutes} min" if hours else f"{minutes} min"


def down_email(name: str, url: str, since: str, error: str) -> tuple[str, str, str]:
    subject = f"Taskoora alert: {name} is down"
    text = (f"{name} ({url}) has not answered since {_ist(since)}.\nLast result: {error}.\n\n"
            "Restaurants may not be able to use it. You will get one more email when it is back up.\n\nTaskoora admin panel")
    body = (f"<p><b>{name}</b> (<a href=\"{url}\">{url}</a>) has not answered since <b>{_ist(since)}</b>.</p>"
            f"<p style=\"color:#52525b\">Last result: {error}</p>"
            "<p>Restaurants may not be able to use it. You will get one more email when it is back up.</p>")
    return subject, text, email_service.wrap_html(f"{name} is down", body)


def up_email(name: str, url: str, since: str, now: datetime) -> tuple[str, str, str]:
    lasted = _duration(since, now)
    subject = f"Taskoora: {name} is back up"
    text = f"{name} ({url}) is answering again. It was down for about {lasted} (since {_ist(since)}).\n\nTaskoora admin panel"
    body = (f"<p><b>{name}</b> (<a href=\"{url}\">{url}</a>) is answering again.</p>"
            f"<p>It was down for about <b>{lasted}</b>, since {_ist(since)}.</p>")
    return subject, text, email_service.wrap_html(f"{name} is back up", body)


async def run_once(db, logger, now=None, checker=check, failures_needed=None) -> list[dict]:
    now = now or datetime.now(timezone.utc)
    needed = failures_needed or int(os.environ.get("UPTIME_FAILURES_BEFORE_ALERT", "3") or 3)
    results = []
    for name, url in targets():
        ok, detail = await asyncio.to_thread(checker, url)
        state = await db.uptime_monitors.find_one({"url": url}, {"_id": 0}) or {}
        failures = 0 if ok else int(state.get("consecutive_failures") or 0) + 1
        update = {"name": name, "url": url, "last_checked_at": now.isoformat(), "last_result": detail,
                  "consecutive_failures": failures}
        if not ok and failures == 1:
            update["first_failure_at"] = now.isoformat()
        await db.uptime_monitors.update_one({"url": url}, {"$set": update, "$setOnInsert": {"status": "up"}}, upsert=True)
        to = alert_address()
        if not ok and failures >= needed:
            # Claim the alert first so only one email is ever sent for this outage.
            claimed = await db.uptime_monitors.update_one({"url": url, "status": {"$ne": "down"}},
                                                          {"$set": {"status": "down", "down_since": state.get("first_failure_at") or now.isoformat()}})
            if claimed.modified_count:
                since = state.get("first_failure_at") or now.isoformat()
                logger.error("Uptime: %s is down (%s)", name, detail)  # error level also reaches Sentry
                if to:
                    await email_service.send(to, *down_email(name, url, since, detail))
        if ok:
            recovered = await db.uptime_monitors.find_one_and_update(
                {"url": url, "status": "down"}, {"$set": {"status": "up", "up_since": now.isoformat()}})
            if recovered:
                since = recovered.get("down_since") or now.isoformat()
                logger.warning("Uptime: %s is back up", name)
                if to:
                    await email_service.send(to, *up_email(name, url, since, now))
        results.append({"name": name, "url": url, "ok": ok, "detail": detail, "failures": failures})
    return results


async def worker(db, logger):
    interval = max(60, int(os.environ.get("UPTIME_INTERVAL_SECONDS", "300") or 300))
    await asyncio.sleep(30)  # let the server finish starting
    while True:
        try:
            await run_once(db, logger)
        except Exception as exc:  # keep watching even if one round fails
            logger.exception("Uptime watch round failed: %s", exc)
        await asyncio.sleep(interval)


async def status(db) -> list[dict]:
    return await db.uptime_monitors.find({}, {"_id": 0}).sort("name", 1).to_list(50)

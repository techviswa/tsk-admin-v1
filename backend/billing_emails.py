"""Emails about Taskoora's own subscription charges (not the restaurant's customer bills)."""

import html as html_lib
from datetime import datetime, timezone

import email_service
import subscription_dates

PLAN_WORDS = {"free": "Free", "starter": "Starter", "pro": "Growth", "growth": "Growth", "business": "Enterprise", "enterprise": "Enterprise"}
METHOD_WORDS = {"upi": "UPI", "bank_transfer": "Bank transfer", "cash": "Cash", "cheque": "Cheque", "card": "Card", "other": "Other"}


def rupees(amount) -> str:
    """Indian digit grouping: 124990 -> ₹1,24,990; paise shown only when present."""
    value = round(float(amount or 0), 2)
    whole, paise = divmod(round(value * 100), 100)
    digits = str(int(whole))
    if len(digits) > 3:
        head, tail = digits[:-3], digits[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        digits = ",".join(groups + [tail])
    return f"₹{digits}" + (f".{paise:02d}" if paise else "")


def ist_date(value) -> str:
    parsed = subscription_dates.parse(value) if value else None
    if not parsed:
        return "—"
    return parsed.astimezone(subscription_dates.IST).strftime("%d %b %Y")


def receipt_email(business_name: str, payment: dict) -> tuple[str, str, str]:
    plan = PLAN_WORDS.get(str(payment.get("plan_slug") or "").lower(), payment.get("plan_name") or "Taskoora")
    cycle = "yearly" if payment.get("billing_cycle") == "yearly" else "monthly"
    rows = [
        ("Receipt number", payment.get("receipt_number") or payment.get("payment_id")),
        ("Business", business_name),
        ("Plan", f"{plan} ({cycle})"),
        ("Amount received", rupees(payment.get("amount"))),
        ("Paid by", METHOD_WORDS.get(payment.get("method"), payment.get("method") or "—")),
        ("Payment date", ist_date(payment.get("paid_on"))),
        ("Paid until", ist_date(payment.get("period_end"))),
    ]
    if payment.get("reference"):
        rows.insert(5, ("Reference", payment["reference"]))
    subject = f"Payment received – {payment.get('receipt_number') or 'Taskoora'}"
    text = (f"Thank you. We have received your payment for {business_name}.\n\n"
            + "\n".join(f"{label}: {value}" for label, value in rows)
            + "\n\nThis is a payment receipt, not a tax invoice.\n\nTaskoora\ncontact@taskoora.com · +91 79938 87666")
    table = "".join(
        f"<tr><td style=\"padding:6px 12px 6px 0;color:#52525b\">{html_lib.escape(str(label))}</td>"
        f"<td style=\"padding:6px 0;font-weight:bold\">{html_lib.escape(str(value))}</td></tr>" for label, value in rows)
    body = (f"<p>Thank you. We have received your payment for <b>{html_lib.escape(business_name)}</b>.</p>"
            f"<table style=\"border-collapse:collapse;font-size:14px;margin:16px 0\">{table}</table>"
            "<p style=\"font-size:12px;color:#71717a\">This is a payment receipt, not a tax invoice.</p>")
    return subject, text, email_service.wrap_html("Payment received", body)


async def owner_email_for(db, business_id: str) -> tuple[str | None, str]:
    business = await db.businesses.find_one({"id": business_id}, {"_id": 0, "name": 1, "email": 1}) or {}
    owner = await db.users.find_one({"business_ids": business_id, "role": "business_owner", "status": {"$ne": "disabled"}},
                                    {"_id": 0, "email": 1}, sort=[("created_at", 1)])
    return (owner or {}).get("email") or business.get("email") or None, business.get("name") or "your business"


async def send_payment_receipt(db, business_id: str, payment: dict, logger) -> bool:
    """Best effort: a failed email never undoes a recorded payment. The outcome is stored on the payment."""
    to, name = await owner_email_for(db, business_id)
    if not to or not email_service.configured():
        return False
    subject, text, html = receipt_email(name, payment)
    sent = await email_service.send(to, subject, text, html)
    await db.billing_payments.update_one({"id": payment["id"]}, {"$set": {
        "receipt_email": {"to": to, "sent": sent, "at": datetime.now(timezone.utc).isoformat()}}})
    if not sent:
        logger.warning("Receipt email for %s was not sent", payment.get("receipt_number"))
    return sent

"""Dates for trials and for payments staff record by hand (UPI, bank transfer, cash).

Pure functions, so the rules are easy to read and test. Timestamps are UTC ISO strings, as everywhere else.
"""
import calendar
from datetime import datetime, timedelta, timezone

DEFAULT_TRIAL_DAYS = 14
MAX_TRIAL_EXTENSION_DAYS = 90
PAID_STATUSES = ("active", "renewal", "past_due")
TRIAL_STATUSES = ("trial", "trialing")
CYCLE_MONTHS = {"monthly": 1, "yearly": 12}
PAYMENT_METHODS = {"upi": "UPI", "bank_transfer": "Bank transfer", "cash": "Cash", "cheque": "Cheque", "card": "Card", "other": "Other"}
IST = timezone(timedelta(hours=5, minutes=30))


def parse(value) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def add_months(moment: datetime, months: int) -> datetime:
    """Calendar months, like Razorpay: 31 Jan + 1 month = 28 (or 29) Feb."""
    month_index = moment.month - 1 + months
    year, month = moment.year + month_index // 12, month_index % 12 + 1
    return moment.replace(year=year, month=month, day=min(moment.day, calendar.monthrange(year, month)[1]))


def is_free_plan(plan: dict | None) -> bool:
    return (plan or {}).get("slug") == "free"


def trial_days(plan: dict | None) -> int:
    """A plan's own trial length; plans without one (or 0) get the standard 14 days, never an instant expiry."""
    try:
        days = int((plan or {}).get("trial_days") or 0)
    except (TypeError, ValueError):
        days = 0
    return days if days > 0 else DEFAULT_TRIAL_DAYS


def trial_end_for(plan: dict | None, start: datetime) -> str:
    return (start + timedelta(days=trial_days(plan))).isoformat()


def first_period_end(plan: dict | None, cycle: str, start: datetime) -> str | None:
    """The Free plan never needs renewing, so it has no end date (and can never lapse into "unpaid")."""
    if is_free_plan(plan):
        return None
    return add_months(start, CYCLE_MONTHS.get(cycle, 1)).isoformat()


def extended_trial_end(sub: dict, days: int, now: datetime) -> str:
    """Extra days count from the current trial end, or from today if the trial has already ended."""
    current = parse(sub.get("trial_end"))
    base = current if current and current > now else now
    return (base + timedelta(days=days)).isoformat()


def paid_period(sub: dict, cycle: str, paid_at: datetime, same_plan: bool = True) -> tuple[str, str]:
    """(start, end) of the period a recorded payment pays for.

    A renewal of the same plan continues from the current end date, so paying early never loses days and paying a
    few days late (past_due) does not get those days free. Anything else (a trial converting, an expired or
    cancelled business coming back, a different plan) starts on the day it was paid.
    """
    current_end = parse(sub.get("current_period_end"))
    renewing = same_plan and sub.get("status") in PAID_STATUSES and current_end is not None
    start = current_end if renewing else paid_at
    return start.isoformat(), add_months(start, CYCLE_MONTHS.get(cycle, 1)).isoformat()


def pos_period_end(status: str | None, sub: dict) -> str | None:
    """The date the POS shows as "ends on": the trial end during a trial, otherwise the paid-until date."""
    if status in TRIAL_STATUSES and sub.get("trial_end"):
        return sub.get("trial_end")
    return sub.get("current_period_end")


def financial_year(moment: datetime) -> str:
    """Indian financial year (April to March) in IST, e.g. 23 Dec 2026 -> "26-27"."""
    local = moment.astimezone(IST)
    start = local.year if local.month >= 4 else local.year - 1
    return f"{start % 100:02d}-{(start + 1) % 100:02d}"


def receipt_number(financial_year_label: str, sequence: int) -> str:
    return f"TSK/{financial_year_label}/{sequence:04d}"

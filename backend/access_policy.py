"""Pay before access: a restaurant's POS stays closed until its first payment is received.

Switched on with PAYMENT_BEFORE_ACCESS=true. A new subscription is then saved as "pending_payment" (the POS is told
"suspended", so nobody can sign in) together with what must be paid:
  trial  - a paid plan started as a trial: the small access fee (TRIAL_ACCESS_FEE_RUPEES, default 9)
  demo   - the Free plan: the same access fee
  paid   - a paid plan started straight away: the plan's price for the chosen billing cycle
A payment recorded by hand, or a Razorpay payment, then opens the POS.
"""
import os

import subscription_dates

PENDING = "pending_payment"
ACCESS_FEE_KINDS = ("trial", "demo")


def enabled(environ=os.environ) -> bool:
    return (environ.get("PAYMENT_BEFORE_ACCESS") or "false").strip().lower() == "true"


def trial_fee(environ=os.environ) -> int:
    try:
        return max(1, int(environ.get("TRIAL_ACCESS_FEE_RUPEES") or 9))
    except (TypeError, ValueError):
        return 9


def awaiting_for(plan: dict, requested_status: str, cycle: str, environ=os.environ) -> dict:
    """What this business must pay before its POS opens."""
    if subscription_dates.is_free_plan(plan):
        return {"kind": "demo", "amount": trial_fee(environ), "billing_cycle": cycle}
    if requested_status in subscription_dates.TRIAL_STATUSES:
        return {"kind": "trial", "amount": trial_fee(environ), "billing_cycle": cycle}
    price = ((plan or {}).get("pricing") or {}).get(cycle) or 0
    # A plan with no list price (Enterprise) is paid at the price agreed with the customer.
    return {"kind": "paid", "amount": price if price > 0 else None, "billing_cycle": cycle}


def is_access_fee(sub: dict, purpose=None) -> bool:
    """Is the next payment on this subscription the small fee that starts a trial or demo?"""
    awaiting = (sub or {}).get("awaiting_payment") or {}
    return (sub or {}).get("status") == PENDING and awaiting.get("kind") in ACCESS_FEE_KINDS and (purpose or "access_fee") == "access_fee"

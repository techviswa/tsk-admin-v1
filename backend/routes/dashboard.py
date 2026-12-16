"""The home page: stats, sales trend and "needs attention". Mounted at /api/dashboard."""

from datetime import datetime, timedelta, timezone
from fastapi import APIRouter, HTTPException, Query, Request
from platform_rbac import has_platform_permission, is_platform_staff
from pos_projection import bill_revenue_expression, money as pos_money, summarize as summarize_pos_collection
from typing import Optional
from core.database import db
from core.pos_read_scope import pos_business_filter, pos_read_filter
from core.security import get_current_user, require_business_admin_scope, require_platform_permission

dashboard_router = APIRouter(prefix="/dashboard", tags=["dashboard"])

@dashboard_router.get("/stats")
async def get_dashboard_stats(request: Request, business_id: Optional[str] = Query(None)):
    user = await get_current_user(request)
    base = await pos_business_filter(user, business_id)
    if is_platform_staff(user):
        require_platform_permission(user, "businesses.read")
    # Counts and money use exactly the same permission filters as the detail screens.
    metrics = {
        "total_products": ("products", "products"), "total_orders": ("sales-orders", "pos_sales_orders"),
        "total_bills": ("bills", "pos_bills"), "total_inventory_items": ("inventory", "pos_inventory_admin"),
        "total_staff_records": ("staff-shifts", "pos_staff_shifts"), "total_tables": ("tables", "pos_tables"),
        "total_kitchen_tickets": ("kitchen-kot", "pos_kitchen_kot"),
    }
    result = {}
    for key, (resource, collection) in metrics.items():
        try:
            query = await pos_read_filter(user, business_id, resource)
            result[key] = await db[collection].count_documents(query)
        except HTTPException as exc:
            if exc.status_code != 403:
                raise
            result[key] = None
    try:
        revenue_query = await pos_read_filter(user, business_id, "reports")
        revenue_query = {"$and": [revenue_query, {"status": {"$nin": ["void", "cancelled", "canceled"]}}]}
        revenue = await summarize_pos_collection(db.pos_bills, revenue_query, bill_revenue_expression())
        result.update(total_revenue=revenue["amount_total"], revenue_by_currency=revenue["amount_by_currency"],
                      invalid_revenue_amounts=revenue["invalid_amounts"])
    except HTTPException as exc:
        if exc.status_code != 403:
            raise
        result.update(total_revenue=None, revenue_by_currency=[], invalid_revenue_amounts=0)
    management_ids = []
    if not is_platform_staff(user):
        for target in ([business_id] if business_id else user.get("business_ids", [])):
            try:
                await require_business_admin_scope(user, target, permission="businesses.read")
                management_ids.append(target)
            except HTTPException as exc:
                if exc.status_code not in {403, 404}:
                    raise
    admin_query = ({"business_id": business_id} if business_id else {}) if is_platform_staff(user) else {"business_id": {"$in": management_ids}}
    allowed_ids = [business_id] if business_id else user.get("business_ids", [])
    business_query = ({"id": business_id} if business_id else {}) if is_platform_staff(user) else {"id": {"$in": allowed_ids}}
    users_query = ({"business_ids": business_id} if business_id else {}) if is_platform_staff(user) else {"business_ids": {"$in": management_ids}}
    can_audit = has_platform_permission(user, "audit.read") if is_platform_staff(user) else bool(management_ids)
    result.update(
        total_businesses=await db.businesses.count_documents(business_query),
        total_users=await db.users.count_documents(users_query),
        active_modules=await db.business_modules.count_documents({**admin_query, "enabled": True}),
        total_feature_flags=await db.feature_flags.count_documents(admin_query),
        total_integrations=await db.integrations.count_documents(admin_query),
        total_outlets=await db.outlets.count_documents({**base, "status": "active"}),
        recent_activity=await db.audit_logs.find(admin_query, {"_id": 0}).sort("created_at", -1).limit(10).to_list(10) if can_audit else [],
        revenue_definition="Invoice totals after refunds, including tax; void and cancelled invoices excluded. Not cash receipts.",
    )
    return result


@dashboard_router.get("/sales-trend")
async def get_sales_trend(request: Request, business_id: str = Query(...), days: int = Query(14, ge=7, le=90)):
    """Daily sales (invoice totals after refunds, void and cancelled excluded) per Indian calendar day, so the
    home page can show a trend. Days without sales are returned as zero; mixed currencies are never summed."""
    user = await get_current_user(request)
    query = await pos_read_filter(user, business_id, "reports")
    start = (datetime.now(timezone.utc) + timedelta(hours=5, minutes=30)).date() - timedelta(days=days - 1)
    amount = {"$convert": {"input": bill_revenue_expression(), "to": "decimal", "onError": None, "onNull": None}}
    day = {"$dateToString": {"format": "%Y-%m-%d", "timezone": "Asia/Kolkata",
                             "date": {"$dateFromString": {"dateString": "$created_at", "onError": None, "onNull": None}}}}
    rows = await db.pos_bills.aggregate([
        {"$match": {"$and": [query, {"status": {"$nin": ["void", "cancelled", "canceled"]}},
                             {"created_at": {"$gte": (start - timedelta(days=1)).isoformat()}}]}},
        {"$project": {"day": day, "amount": amount,
                      "currency": {"$ifNull": ["$currency", {"$ifNull": ["$metadata.currency", "unspecified"]}]}}},
        {"$match": {"day": {"$gte": start.isoformat()}}},
        {"$group": {"_id": {"day": "$day", "currency": "$currency"}, "amount": {"$sum": "$amount"}, "bills": {"$sum": 1}}},
    ]).to_list(1000)
    currencies = sorted({row["_id"]["currency"] for row in rows})
    by_day = {}
    for row in rows:
        entry = by_day.setdefault(row["_id"]["day"], {"amount": 0, "bills": 0})
        entry["amount"] += pos_money(row["amount"]) or 0
        entry["bills"] += row["bills"]
    series = []
    for offset in range(days):
        date = (start + timedelta(days=offset)).isoformat()
        entry = by_day.get(date, {"amount": 0, "bills": 0})
        series.append({"date": date, "amount": None if len(currencies) > 1 else round(entry["amount"], 2), "bills": entry["bills"]})
    return {"days": series, "currency": currencies[0] if len(currencies) == 1 else ("mixed" if currencies else None),
            "definition": "Invoice totals after refunds, including tax, by Indian calendar day. Void and cancelled invoices excluded."}


@dashboard_router.get("/attention")
async def get_attention_items(request: Request):
    """What platform staff should look at today, most urgent first. Every item links to the screen that fixes it."""
    user = await get_current_user(request)
    if not is_platform_staff(user):
        raise HTTPException(status_code=403, detail="Only Taskoora staff see the platform attention list")
    require_platform_permission(user, "businesses.read")
    now = datetime.now(timezone.utc)
    names = {b["id"]: b.get("name") or "Unnamed business" async for b in db.businesses.find({}, {"_id": 0, "id": 1, "name": 1})}
    items = []

    def add(severity, kind, business_id, title, detail, link):
        items.append({"severity": severity, "kind": kind, "business_id": business_id,
                      "business_name": names.get(business_id, "Unknown business"), "title": title, "detail": detail, "link": link})

    async for sub in db.subscriptions.find({"status": {"$in": ["past_due", "suspended", "expired", "trial", "trialing"]}}, {"_id": 0}):
        status, business_id = sub.get("status"), sub.get("business_id")
        if status in ("past_due", "suspended", "expired"):
            words = {"past_due": "Payment overdue", "suspended": "Subscription suspended", "expired": "Subscription expired"}[status]
            add("high" if status != "expired" else "medium", "billing", business_id, words,
                "The owner may lose access to paid features.", "/subscriptions")
            continue
        try:
            trial_end = datetime.fromisoformat(str(sub.get("trial_end")).replace("Z", "+00:00"))
            trial_end = trial_end if trial_end.tzinfo else trial_end.replace(tzinfo=timezone.utc)
        except ValueError:
            continue
        days_left = (trial_end - now).days
        if days_left < 0:
            add("medium", "trial", business_id, "Trial has ended", "Convert to a paid plan or extend the trial.", "/subscriptions")
        elif days_left <= 7:
            add("medium", "trial", business_id, f"Trial ends in {days_left} day{'s' if days_left != 1 else ''}",
                "A good moment to call the owner about a paid plan.", "/subscriptions")

    async for business in db.businesses.find({"pos_connection_state": "setup_required"}, {"_id": 0, "id": 1}):
        add("high", "pos", business["id"], "POS connection needs setup", "Automatic updates from the POS are paused.", "/businesses")

    failed = db.pos_change_jobs.aggregate([
        {"$match": {"status": "failed"}},
        {"$group": {"_id": {"business_id": "$business_id", "plan": {"$eq": ["$resource", "tenant-entitlements"]}}, "count": {"$sum": 1}}},
    ])
    async for row in failed:
        business_id, plan_delivery = row["_id"]["business_id"], row["_id"]["plan"]
        if plan_delivery:
            add("high", "pos", business_id, "Plan change has not reached the POS",
                "It is retried automatically every 15 minutes. Check the POS is online.", "/business-control")
        else:
            add("low", "sync", business_id, f"{row['count']} POS area{'s' if row['count'] != 1 else ''} could not be refreshed",
                "Retried automatically; open POS connection to retry now.", "/pos-bridge")

    order = {"high": 0, "medium": 1, "low": 2}
    items.sort(key=lambda item: (order[item["severity"]], item["business_name"] or ""))
    counts = {}
    async for row in db.subscriptions.aggregate([{"$group": {"_id": "$status", "count": {"$sum": 1}}}]):
        counts[row["_id"] or "unknown"] = row["count"]
    return {"items": items, "subscriptions_by_status": counts, "checked_at": now.isoformat()}

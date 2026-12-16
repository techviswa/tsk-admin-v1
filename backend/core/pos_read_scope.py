"""Which POS records a signed-in user may read (business, outlet and role scope)."""

from fastapi import HTTPException
from platform_rbac import has_platform_permission, is_platform_staff
from pos_access import tenant_read_scope
from typing import Optional
from core.database import db
from core.security import validate_business_access


POS_ADMIN_RESOURCES = {
    "sales-orders": {"priority": 1, "collection": "pos_sales_orders", "label": "POS Orders / Sales", "statuses": ["draft", "open", "paid", "refunded", "void"]},
    "payments": {"priority": 2, "collection": "pos_payments", "label": "Payments", "statuses": ["pending", "paid", "failed", "refunded", "reconciled"]},
    "bills": {"priority": 3, "collection": "pos_bills", "label": "Bills / Invoices", "statuses": ["draft", "open", "paid", "partial", "void", "refunded"]},
    "inventory": {"priority": 4, "collection": "pos_inventory_admin", "label": "Inventory Management", "statuses": ["active", "low_stock", "out_of_stock", "inactive"]},
    "customers": {"priority": 5, "collection": "pos_customers", "label": "Customers / CRM", "statuses": ["active", "vip", "blocked", "inactive"]},
    "tables": {"priority": 6, "collection": "pos_tables", "label": "Table Management", "statuses": ["available", "occupied", "reserved", "blocked"]},
    "reservations": {"priority": 7, "collection": "pos_reservations", "label": "Reservations", "statuses": ["reserved", "seated", "completed", "cancelled", "no_show"]},
    "kitchen-kot": {"priority": 8, "collection": "pos_kitchen_kot", "label": "Kitchen / KOT", "statuses": ["pending", "preparing", "ready", "served", "cancelled"]},
    "reports-analytics": {"priority": 9, "collection": "pos_reports_analytics", "label": "Reports & Analytics", "statuses": ["draft", "ready", "scheduled", "archived"]},
    "taxes-charges": {"priority": 10, "collection": "pos_taxes_charges", "label": "Taxes & Charges", "statuses": ["active", "inactive"]},
    "discounts-coupons": {"priority": 11, "collection": "pos_discounts_coupons", "label": "Discounts / Coupons", "statuses": ["active", "scheduled", "expired", "inactive"]},
    "staff-shifts": {"priority": 12, "collection": "pos_staff_shifts", "label": "Staff Shifts / Attendance", "statuses": ["scheduled", "clocked_in", "completed", "missed"]},
    "suppliers-purchasing": {"priority": 13, "collection": "pos_suppliers_purchasing", "label": "Suppliers / Purchasing", "statuses": ["draft", "ordered", "received", "cancelled"]},
    "expenses": {"priority": 14, "collection": "pos_expenses", "label": "Expenses", "statuses": ["pending", "approved", "paid", "rejected"]},
    "hardware-printers": {"priority": 15, "collection": "pos_hardware_printers", "label": "Hardware / Printer Settings", "statuses": ["online", "offline", "maintenance", "disabled"]},
    "role-permissions": {"priority": 16, "collection": "pos_role_permissions", "label": "Permissions Matrix", "statuses": ["active", "review", "disabled"]},
    "notifications": {"priority": 17, "collection": "pos_notifications", "label": "Notifications", "statuses": ["enabled", "paused", "disabled"]},
    "import-export": {"priority": 18, "collection": "pos_import_export", "label": "Import / Export", "statuses": ["queued", "processing", "completed", "failed"]},
    "integrations-webhooks": {"priority": 19, "collection": "pos_integrations_webhooks", "label": "Webhooks / Integrations", "statuses": ["connected", "failing", "disabled", "pending"]},
    "audit-security": {"priority": 20, "collection": "pos_audit_security", "label": "Audit & Security", "statuses": ["open", "reviewed", "resolved", "ignored"]},
    "qr-ordering": {"priority": 21, "collection": "pos_qr_ordering", "label": "QR Ordering", "statuses": ["active", "inactive", "completed", "closed"]},
    "central-kitchen": {"priority": 22, "collection": "pos_central_kitchen", "label": "Central Kitchen", "statuses": ["draft", "requested", "ordered", "received", "allocated", "dispatched", "completed", "cancelled"]},
}

async def pos_business_filter(user: dict, business_id: Optional[str]) -> dict:
    query = {"tenant_scope_status": {"$ne": "quarantined"}, "source_present": {"$ne": False}, "deleted_at": None}
    if is_platform_staff(user):
        if business_id:
            await validate_business_access(user, business_id)
            query["business_id"] = business_id
        return query
    allowed = user.get("business_ids", [])
    if business_id:
        if business_id not in allowed:
            raise HTTPException(status_code=403, detail="Business access denied")
        await validate_business_access(user, business_id)
        query["business_id"] = business_id
    else:
        active = []
        for target in allowed:
            try:
                await validate_business_access(user, target)
                active.append(target)
            except HTTPException as exc:
                if exc.status_code not in {403, 404}:
                    raise
        query["business_id"] = {"$in": active}
    return query


async def pos_read_filter(user, business_id, resource):
    query = await pos_business_filter(user, business_id)
    if is_platform_staff(user):
        # Platform roles are explicit: operations cannot inspect payroll/marketing
        # merely because they can read the business directory.
        permission = {"payroll": "pos.payroll.read", "payslips": "pos.payroll.read", "marketing": "pos.marketing.read", "marketing-delivery": "pos.marketing.read",
                      "customer-profiles": "pos.customers.read", "customers": "pos.customers.read",
                      "loyalty-ledger": "pos.customers.read", "gift-cards": "pos.gift_cards.read", "gift-card-transactions": "pos.gift_cards.read", "tips": "pos.tips.read", "tip-payouts": "pos.tips.read"}.get(resource, "pos.read")
        if not has_platform_permission(user, permission):
            raise HTTPException(403, "This platform role cannot inspect these POS records")
        return query
    conditions = []
    for target in ([business_id] if business_id else user.get("business_ids", [])):
        try:
            business = await validate_business_access(user, target)
            outlets = tenant_read_scope(user, target, resource, local_owner=business.get("owner_id") == user.get("id"), connected=bool(business.get("pos_external_id")))
        except HTTPException:
            if business_id:
                raise
            continue
        condition = {"business_id": target}
        if outlets:
            local_rows = await db.outlets.find({"business_id": target, "pos_external_id": {"$in": outlets}}, {"_id": 0, "id": 1}).to_list(len(outlets))
            condition["$or"] = [{"outlet_id": {"$in": [row["id"] for row in local_rows]}},
                                {"metadata.outlet_id": {"$in": outlets}}, {"metadata.outletId": {"$in": outlets}}]
        conditions.append(condition)
    return {"$and": [query, {"$or": conditions}]} if conditions else {"id": {"$in": []}}

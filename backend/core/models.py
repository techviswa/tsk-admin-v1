"""Request and response shapes for the API."""

from pydantic import BaseModel as SchemaModel, ConfigDict, Field
from typing import List, Optional


class BaseModel(SchemaModel):
    model_config = ConfigDict(allow_inf_nan=False)


class LoginRequest(BaseModel):
    # Length limits: without them one request could store megabytes in the failed-sign-in records.
    email: str = Field(max_length=254)
    password: str = Field(max_length=200)

class RegisterRequest(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=200)
    name: str = Field(max_length=120)

class ShopDetails(BaseModel):
    """What is printed on the restaurant's bills. Every field is optional; the POS keeps the checked copy."""
    phone: Optional[str] = Field(None, max_length=60)
    address: Optional[str] = Field(None, max_length=1200)
    gst_scheme: Optional[str] = Field(None, max_length=20)
    gst: Optional[str] = Field(None, max_length=40)
    legal_name: Optional[str] = Field(None, max_length=200)
    fssai: Optional[str] = Field(None, max_length=30)

class BusinessCreate(BaseModel):
    name: str
    type: str
    plan: str = "starter"
    branding: dict = {}
    owner_name: Optional[str] = None
    owner_email: Optional[str] = None
    owner_password: Optional[str] = None
    # Set after staff confirm that this email's existing owner account should also own the new business.
    confirm_existing_owner: bool = False
    qr_organization_id: Optional[str] = None
    qr_setup_mode: str = "none"
    outlet_name: Optional[str] = None
    qr_code_type: str = "dynamic"
    qr_target_url: Optional[str] = None
    shop_details: Optional[ShopDetails] = None

class BusinessUpdate(BaseModel):
    expected_source_updated_at: Optional[str] = None
    name: Optional[str] = Field(None, min_length=1, max_length=120)
    type: Optional[str] = None
    plan: Optional[str] = None
    status: Optional[str] = None
    branding: Optional[dict] = None
    qr_organization_id: Optional[str] = None
    reason: Optional[str] = None

class BusinessProvisionRequest(BaseModel):
    owner_name: Optional[str] = None
    owner_email: Optional[str] = None
    owner_password: Optional[str] = None
    confirm_existing_owner: bool = False

class ClientCreate(BaseModel):
    owner_name: str
    email: str = ""
    phone: str = ""
    status: str = "active"
    business_ids: List[str] = []
    notes: str = ""

class ClientUpdate(BaseModel):
    owner_name: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    status: Optional[str] = None
    business_ids: Optional[List[str]] = None
    notes: Optional[str] = None

class OutletCreate(BaseModel):
    request_id: Optional[str] = None
    name: str
    code: Optional[str] = None
    address: str = ""
    manager_name: str = ""
    phone: str = ""
    status: str = "active"

class OutletUpdate(BaseModel):
    expected_updated_at: Optional[str] = Field(None, max_length=64)
    name: Optional[str] = None
    code: Optional[str] = None
    address: Optional[str] = None
    manager_name: Optional[str] = None
    phone: Optional[str] = None
    status: Optional[str] = None

class ProductCreate(BaseModel):
    name: str
    price: float = Field(0, ge=0, le=9999999999.99)
    stock: int = Field(0, ge=0, le=2147483647)
    category: str = "General"
    business_id: Optional[str] = None
    outlet_id: Optional[str] = None
    active: bool = True
    source: str = "admin"
    external_id: Optional[str] = None
    request_id: Optional[str] = None

class ProductUpdate(BaseModel):
    expected_updated_at: Optional[str] = Field(None, max_length=64)
    name: Optional[str] = None
    price: Optional[float] = Field(None, ge=0, le=9999999999.99)
    stock: Optional[int] = Field(None, ge=0, le=2147483647)
    category: Optional[str] = None
    business_id: Optional[str] = None
    outlet_id: Optional[str] = None
    active: Optional[bool] = None
    source: Optional[str] = None
    external_id: Optional[str] = None


class ProductSourceLink(BaseModel):
    source_id: str = Field(min_length=1, max_length=200)
    reason: str = Field(min_length=8, max_length=500)
    archive_duplicate: bool = False

class QRCodeCreate(BaseModel):
    name: str
    type: str = "dynamic"
    target_url: str
    business_id: Optional[str] = None
    outlet_id: Optional[str] = None
    qr_restaurant_id: Optional[str] = None
    description: str = ""
    status: str = "active"

class QRCodeUpdate(BaseModel):
    name: Optional[str] = None
    type: Optional[str] = None
    target_url: Optional[str] = None
    business_id: Optional[str] = None
    outlet_id: Optional[str] = None
    qr_restaurant_id: Optional[str] = None
    description: Optional[str] = None
    status: Optional[str] = None

class UserCreate(BaseModel):
    email: str
    name: str
    password: str
    role: str = "staff"
    business_ids: List[str] = []

class UserUpdate(BaseModel):
    name: Optional[str] = None
    email: Optional[str] = None
    password: Optional[str] = None
    role: Optional[str] = None
    status: Optional[str] = None
    business_ids: Optional[List[str]] = None

class FeatureFlagCreate(BaseModel):
    key: str
    name: str
    description: str = ""
    enabled: bool = False

class FeatureFlagUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    enabled: Optional[bool] = None

class SettingUpdate(BaseModel):
    value: str

class ModuleToggle(BaseModel):
    enabled: bool
    config: dict = {}
    override_reason: str = ""

class IntegrationCreate(BaseModel):
    slug: str
    name: str
    type: str
    config: dict = {}

class IntegrationUpdate(BaseModel):
    name: Optional[str] = None
    status: Optional[str] = None
    config: Optional[dict] = None

class PlanCreate(BaseModel):
    name: str
    slug: str
    description: str = ""
    trial_days: int = 14
    pricing: dict = {"monthly": 0, "yearly": 0, "currency": "USD"}
    limits: dict = {"max_outlets": 1, "max_users": 3, "max_modules": 3, "max_integrations": 0, "max_products": 500, "max_transactions_monthly": 1000}
    included_modules: List[str] = []
    features: dict = {}
    sort_order: int = 0

class PlanUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    is_active: Optional[bool] = None
    trial_days: Optional[int] = None
    pricing: Optional[dict] = None
    limits: Optional[dict] = None
    included_modules: Optional[List[str]] = None
    features: Optional[dict] = None
    sort_order: Optional[int] = None

class SubscriptionCreate(BaseModel):
    business_id: str
    plan_id: str
    billing_cycle: str = "monthly"
    status: str = "trial"

class SubscriptionUpdate(BaseModel):
    plan_id: Optional[str] = None
    status: Optional[str] = None
    billing_cycle: Optional[str] = None
    current_period_end: Optional[str] = None
    trial_end: Optional[str] = None
    metadata: Optional[dict] = None
    reason: Optional[str] = None

class TrialExtension(BaseModel):
    days: int = Field(ge=1, le=90)
    reason: str = ""

class FreeAccessGrant(BaseModel):
    """Taskoora staff opening a restaurant's POS without a payment."""
    # "trial": a trial of this many days. "complimentary": the plan itself, free, for this many days.
    kind: str
    days: int = Field(ge=1, le=366)
    reason: str = Field(min_length=5, max_length=300)

class ManualPaymentCreate(BaseModel):
    """A payment Taskoora received outside Razorpay: UPI, bank transfer, cash or cheque."""
    amount: float = Field(gt=0, le=10_000_000)
    method: str
    reference: str = Field("", max_length=80)
    paid_on: Optional[str] = None
    billing_cycle: Optional[str] = None
    plan_id: Optional[str] = None
    note: str = Field("", max_length=500)
    # "access_fee": the small payment that starts a trial or demo. "plan": the plan's own price. Left empty,
    # a business still waiting for its first payment on a trial or demo is taken to be paying the access fee.
    purpose: Optional[str] = None

class BusinessAddonCreate(BaseModel):
    business_id: str
    addon_id: str
    quantity: int = 1
    status: str = "active"

class EntitlementOverrideCreate(BaseModel):
    business_id: str
    feature_code: str
    enabled: bool = True
    reason: str = ""

class LimitOverrideCreate(BaseModel):
    business_id: str
    limit_code: str
    value: object
    reason: str = ""

class POSAdminRecord(BaseModel):
    title: str
    business_id: Optional[str] = None
    outlet_id: Optional[str] = None
    status: str = "active"
    category: Optional[str] = None
    owner_name: Optional[str] = None
    contact: Optional[str] = None
    amount: Optional[float] = None
    due_date: Optional[str] = None
    notes: str = ""
    payment_status: Optional[str] = None
    refund_status: Optional[str] = None
    payment_method: Optional[str] = None
    receipt_number: Optional[str] = None
    invoice_number: Optional[str] = None
    order_items: List[dict] = []
    movement_type: Optional[str] = None
    movement_quantity: Optional[float] = None
    reorder_level: Optional[float] = None
    stock_by_outlet: dict = {}
    phone: Optional[str] = None
    email: Optional[str] = None
    loyalty_points: Optional[int] = None
    order_history: List[dict] = []
    dining_area: Optional[str] = None
    table_status: Optional[str] = None
    table_qr_code: Optional[str] = None
    reservations: List[dict] = []
    ticket_items: List[dict] = []
    chef_name: Optional[str] = None
    item_statuses: dict = {}
    report_type: Optional[str] = None
    tax_rate: Optional[float] = None
    service_charge: Optional[float] = None
    packaging_charge: Optional[float] = None
    delivery_charge: Optional[float] = None
    tax_mode: Optional[str] = None
    coupon_code: Optional[str] = None
    discount_type: Optional[str] = None
    discount_value: Optional[float] = None
    applies_to: Optional[str] = None
    usage_limit: Optional[int] = None
    metadata: dict = {}

class POSAdminRecordUpdate(BaseModel):
    title: Optional[str] = None
    business_id: Optional[str] = None
    outlet_id: Optional[str] = None
    status: Optional[str] = None
    category: Optional[str] = None
    owner_name: Optional[str] = None
    contact: Optional[str] = None
    amount: Optional[float] = None
    due_date: Optional[str] = None
    notes: Optional[str] = None
    payment_status: Optional[str] = None
    refund_status: Optional[str] = None
    payment_method: Optional[str] = None
    receipt_number: Optional[str] = None
    invoice_number: Optional[str] = None
    order_items: Optional[List[dict]] = None
    movement_type: Optional[str] = None
    movement_quantity: Optional[float] = None
    reorder_level: Optional[float] = None
    stock_by_outlet: Optional[dict] = None
    phone: Optional[str] = None
    email: Optional[str] = None
    loyalty_points: Optional[int] = None
    order_history: Optional[List[dict]] = None
    dining_area: Optional[str] = None
    table_status: Optional[str] = None
    table_qr_code: Optional[str] = None
    reservations: Optional[List[dict]] = None
    ticket_items: Optional[List[dict]] = None
    chef_name: Optional[str] = None
    item_statuses: Optional[dict] = None
    report_type: Optional[str] = None
    tax_rate: Optional[float] = None
    service_charge: Optional[float] = None
    packaging_charge: Optional[float] = None
    delivery_charge: Optional[float] = None
    tax_mode: Optional[str] = None
    coupon_code: Optional[str] = None
    discount_type: Optional[str] = None
    discount_value: Optional[float] = None
    applies_to: Optional[str] = None
    usage_limit: Optional[int] = None
    metadata: Optional[dict] = None

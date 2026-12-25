// The POS areas shown by POSAdminPage: titles, column labels, status colours, and how a record
// becomes the edit form and back. Pure data and functions, no React state.
import {
  BarChart3, Bell, Boxes, CalendarClock, CalendarDays, ChefHat, FileLock2, HandCoins, Plug,
  Printer, Receipt, ShieldCheck, ShoppingBag, Table2, Tags, Truck, Users, WalletCards, Download
} from 'lucide-react';

export const RESOURCE_CONFIG = {
  'sales-orders': {
    title: 'POS Orders / Sales',
    icon: ShoppingBag,
    primary: 'Order / Sale',
    category: 'Channel',
    owner: 'Customer / Cashier',
    contact: 'Receipt / Ref',
    amount: 'Order Total',
    notes: 'Order Notes',
  },
  inventory: {
    title: 'Inventory Management',
    icon: Boxes,
    primary: 'Stock Item',
    category: 'Unit / Category',
    owner: 'Vendor',
    contact: 'SKU / Batch',
    amount: 'Stock Qty',
    notes: 'Stock Notes',
  },
  customers: {
    title: 'Customers / CRM',
    icon: Users,
    primary: 'Customer Name',
    category: 'Segment',
    owner: 'Owner / Account',
    contact: 'Phone / Email',
    amount: 'Lifetime Value',
    notes: 'Customer Notes',
  },
  tables: {
    title: 'Table Management',
    icon: Table2,
    primary: 'Table / Area',
    category: 'Floor / Area',
    owner: 'Assigned Waiter',
    contact: 'QR / Reservation Ref',
    amount: 'Seats',
    notes: 'Table Notes',
  },
  reservations: {
    title: 'Reservations',
    icon: CalendarDays,
    primary: 'Guest / Reservation',
    category: 'Booking Source',
    owner: 'Assigned Table',
    contact: 'Phone / Reservation Ref',
    amount: 'Guests',
    notes: 'Reservation Notes',
  },
  'kitchen-kot': {
    title: 'Kitchen / KOT',
    icon: ChefHat,
    primary: 'Ticket / Station',
    category: 'Kitchen Section',
    owner: 'Chef',
    contact: 'Order Ref',
    amount: 'Items',
    notes: 'Preparation Notes',
  },
  payments: {
    title: 'Payments',
    icon: WalletCards,
    primary: 'Payment Ref',
    category: 'Method',
    owner: 'Customer / Cashier',
    contact: 'Provider Ref',
    amount: 'Amount',
    notes: 'Payment Notes',
  },
  bills: {
    title: 'Bills / Invoices',
    icon: Receipt,
    primary: 'Bill / Invoice',
    category: 'Bill Type',
    owner: 'Customer / Cashier',
    contact: 'Invoice / Receipt Ref',
    amount: 'Bill Total',
    notes: 'Bill Notes',
  },
  'reports-analytics': {
    title: 'Reports & Analytics',
    icon: BarChart3,
    primary: 'Report Name',
    category: 'Report Type',
    owner: 'Owner',
    contact: 'Schedule',
    amount: 'Value',
    notes: 'Report Notes',
  },
  'taxes-charges': {
    title: 'Taxes & Charges',
    icon: Receipt,
    primary: 'Tax / Charge',
    category: 'Type',
    owner: 'Applies To',
    contact: 'Tax Code',
    amount: 'Rate / Amount',
    notes: 'Rule Notes',
  },
  'discounts-coupons': {
    title: 'Discounts / Coupons',
    icon: Tags,
    primary: 'Discount / Coupon',
    category: 'Discount Type',
    owner: 'Audience',
    contact: 'Coupon Code',
    amount: 'Value',
    notes: 'Rules',
  },
  'staff-shifts': {
    title: 'Staff Shifts / Attendance',
    icon: CalendarClock,
    primary: 'Shift Name',
    category: 'Role',
    owner: 'Staff Member',
    contact: 'Shift Time',
    amount: 'Hours',
    notes: 'Attendance Notes',
  },
  'suppliers-purchasing': {
    title: 'Suppliers / Purchasing',
    icon: Truck,
    primary: 'Supplier / PO',
    category: 'Purchase Type',
    owner: 'Supplier',
    contact: 'PO / Invoice Ref',
    amount: 'PO Value',
    notes: 'Purchase Notes',
  },
  expenses: {
    title: 'Expenses',
    icon: HandCoins,
    primary: 'Expense',
    category: 'Expense Type',
    owner: 'Submitted By',
    contact: 'Bill Ref',
    amount: 'Amount',
    notes: 'Expense Notes',
  },
  'hardware-printers': {
    title: 'Hardware / Printer Settings',
    icon: Printer,
    primary: 'Device Name',
    category: 'Device Type',
    owner: 'Outlet / Counter',
    contact: 'IP / Port',
    amount: 'Priority',
    notes: 'Device Notes',
  },
  'role-permissions': {
    title: 'Role Permissions Matrix',
    icon: ShieldCheck,
    primary: 'Role',
    category: 'Module',
    owner: 'Role Owner',
    contact: 'Permission Key',
    amount: 'Rules Count',
    notes: 'Permission Notes',
  },
  notifications: {
    title: 'Notifications',
    icon: Bell,
    primary: 'Notification Rule',
    category: 'Channel',
    owner: 'Audience',
    contact: 'Trigger',
    amount: 'Priority',
    notes: 'Message / Rule',
  },
  'import-export': {
    title: 'Import / Export',
    icon: Download,
    primary: 'Job Name',
    category: 'Data Type',
    owner: 'Requested By',
    contact: 'File / Source',
    amount: 'Rows',
    notes: 'Job Notes',
  },
  'audit-security': {
    title: 'Audit & Security',
    icon: FileLock2,
    primary: 'Security Event',
    category: 'Event Type',
    owner: 'Actor',
    contact: 'IP / Device',
    amount: 'Risk Score',
    notes: 'Investigation Notes',
  },
  'integrations-webhooks': {
    title: 'Integrations / Webhooks',
    icon: Plug,
    primary: 'Integration / Webhook',
    category: 'Provider',
    owner: 'Owner',
    contact: 'Endpoint / Key',
    amount: 'Failure Count',
    notes: 'Integration Notes',
  },
};

// Areas whose "amount" column is money (others are counts or quantities).
export const MONETARY_RESOURCES = ['sales-orders', 'payments', 'bills', 'customers', 'suppliers-purchasing', 'expenses'];

export const STATUS_CLASSES = {
  active: 'bg-emerald-100 text-emerald-700 border-emerald-200',
  paid: 'bg-emerald-100 text-emerald-700 border-emerald-200',
  reconciled: 'bg-emerald-100 text-emerald-700 border-emerald-200',
  available: 'bg-emerald-100 text-emerald-700 border-emerald-200',
  ready: 'bg-emerald-100 text-emerald-700 border-emerald-200',
  online: 'bg-emerald-100 text-emerald-700 border-emerald-200',
  connected: 'bg-emerald-100 text-emerald-700 border-emerald-200',
  completed: 'bg-emerald-100 text-emerald-700 border-emerald-200',
  none: 'bg-zinc-100 text-zinc-600 border-zinc-200',
  partial: 'bg-amber-100 text-amber-700 border-amber-200',
  requested: 'bg-amber-100 text-amber-700 border-amber-200',
  approved: 'bg-blue-100 text-blue-700 border-blue-200',
  scheduled: 'bg-blue-100 text-blue-700 border-blue-200',
  processing: 'bg-blue-100 text-blue-700 border-blue-200',
  open: 'bg-blue-100 text-blue-700 border-blue-200',
  pending: 'bg-amber-100 text-amber-700 border-amber-200',
  low_stock: 'bg-amber-100 text-amber-700 border-amber-200',
  preparing: 'bg-amber-100 text-amber-700 border-amber-200',
  failing: 'bg-red-100 text-red-700 border-red-200',
  failed: 'bg-red-100 text-red-700 border-red-200',
  blocked: 'bg-red-100 text-red-700 border-red-200',
  disabled: 'bg-zinc-100 text-zinc-600 border-zinc-200',
  inactive: 'bg-zinc-100 text-zinc-600 border-zinc-200',
};

export const EMPTY_FORM = {
  title: '',
  business_id: '',
  outlet_id: '',
  status: '',
  category: '',
  owner_name: '',
  contact: '',
  amount: '',
  due_date: '',
  notes: '',
  payment_status: '',
  refund_status: '',
  payment_method: '',
  receipt_number: '',
  invoice_number: '',
  order_items_text: '',
  movement_type: '',
  movement_quantity: '',
  reorder_level: '',
  stock_by_outlet_text: '',
  phone: '',
  email: '',
  loyalty_points: '',
  order_history_text: '',
  dining_area: '',
  table_status: '',
  table_qr_code: '',
  reservations_text: '',
  ticket_items_text: '',
  chef_name: '',
  item_statuses_text: '',
  report_type: '',
  tax_rate: '',
  service_charge: '',
  packaging_charge: '',
  delivery_charge: '',
  tax_mode: '',
  coupon_code: '',
  discount_type: '',
  discount_value: '',
  applies_to: '',
  usage_limit: '',
};

export function formatDate(value) {
  if (!value) return '-';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleDateString('en-IN', { day: 'numeric', month: 'short', year: 'numeric' });
}

export function formatAmount(value) {
  if (value === undefined || value === null || value === '') return '-';
  const number = Number(value);
  return Number.isFinite(number) ? number.toLocaleString(undefined, { maximumFractionDigits: 2 }) : value;
}

export function orderItemsToText(items = []) {
  return JSON.stringify(items || []);
}

export function jsonText(value) {
  if (!value || Object.keys(value || {}).length === 0) return '';
  return JSON.stringify(value, null, 2);
}

export function parseJsonText(value, fallback) {
  if (!value) return fallback;
  return JSON.parse(value);
}

// The edit form for an existing record.
export function recordToForm(record, statuses) {
  return {
    title: record.title || '',
    business_id: record.business_id || '',
    outlet_id: record.outlet_id || '',
    status: record.status || statuses[0] || 'active',
    category: record.category || '',
    owner_name: record.owner_name || '',
    contact: record.contact || '',
    amount: record.amount ?? '',
    due_date: record.due_date || '',
    notes: record.notes || '',
    payment_status: record.payment_status || '',
    refund_status: record.refund_status || '',
    payment_method: record.payment_method || '',
    receipt_number: record.receipt_number || '',
    invoice_number: record.invoice_number || '',
    order_items_text: orderItemsToText(record.order_items || []),
    movement_type: record.movement_type || '',
    movement_quantity: '',
    reorder_level: record.reorder_level ?? '',
    stock_by_outlet_text: jsonText(record.stock_by_outlet || {}),
    phone: record.phone || '',
    email: record.email || '',
    loyalty_points: record.loyalty_points ?? '',
    order_history_text: jsonText(record.order_history || []),
    dining_area: record.dining_area || '',
    table_status: record.table_status || '',
    table_qr_code: record.table_qr_code || '',
    reservations_text: jsonText(record.reservations || []),
    ticket_items_text: jsonText(record.ticket_items || []),
    chef_name: record.chef_name || '',
    item_statuses_text: jsonText(record.item_statuses || {}),
    report_type: record.report_type || '',
    tax_rate: record.tax_rate ?? '',
    service_charge: record.service_charge ?? '',
    packaging_charge: record.packaging_charge ?? '',
    delivery_charge: record.delivery_charge ?? '',
    tax_mode: record.tax_mode || '',
    coupon_code: record.coupon_code || '',
    discount_type: record.discount_type || '',
    discount_value: record.discount_value ?? '',
    applies_to: record.applies_to || '',
    usage_limit: record.usage_limit ?? '',
  };
}

// The form turned back into what the API expects. Returns { payload } or { error } (a message to show).
export function formToPayload(form) {
  let stockByOutlet = {};
  if (form.stock_by_outlet_text) {
    try {
      stockByOutlet = JSON.parse(form.stock_by_outlet_text);
    } catch {
      return { error: 'The outlet stock entries could not be read. Reload the record before saving.' };
    }
  }
  let orderHistory = [];
  let orderItems = [];
  let reservations = [];
  let ticketItems = [];
  let itemStatuses = {};
  try {
    orderItems = parseJsonText(form.order_items_text, []);
    orderHistory = parseJsonText(form.order_history_text, []);
    reservations = parseJsonText(form.reservations_text, []);
    ticketItems = parseJsonText(form.ticket_items_text, []);
    itemStatuses = parseJsonText(form.item_statuses_text, {});
  } catch {
    return { error: 'Some saved record details could not be read. Reload the record before saving.' };
  }
  const payload = {
    ...form,
    business_id: form.business_id || null,
    outlet_id: form.outlet_id || null,
    amount: form.amount === '' ? null : Number(form.amount),
    order_items: orderItems,
    movement_quantity: form.movement_quantity === '' ? null : Number(form.movement_quantity),
    reorder_level: form.reorder_level === '' ? null : Number(form.reorder_level),
    stock_by_outlet: stockByOutlet,
    loyalty_points: form.loyalty_points === '' ? null : Number(form.loyalty_points),
    order_history: orderHistory,
    reservations,
    ticket_items: ticketItems,
    item_statuses: itemStatuses,
    tax_rate: form.tax_rate === '' ? null : Number(form.tax_rate),
    service_charge: form.service_charge === '' ? null : Number(form.service_charge),
    packaging_charge: form.packaging_charge === '' ? null : Number(form.packaging_charge),
    delivery_charge: form.delivery_charge === '' ? null : Number(form.delivery_charge),
    discount_value: form.discount_value === '' ? null : Number(form.discount_value),
    usage_limit: form.usage_limit === '' ? null : Number(form.usage_limit),
    metadata: {},
  };
  delete payload.order_items_text;
  delete payload.stock_by_outlet_text;
  delete payload.order_history_text;
  delete payload.reservations_text;
  delete payload.ticket_items_text;
  delete payload.item_statuses_text;
  return { payload };
}

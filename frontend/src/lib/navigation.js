import {
  LayoutDashboard, Store, Users, Building2, MapPin, Package, CreditCard, Receipt, SlidersHorizontal,
  ShoppingBag, Banknote, Tags, Percent, Wallet, Boxes, Layers, Truck, HandCoins, ChefHat, Table2,
  CalendarDays, QrCode, BellRing, MessageSquare, UserRound, CalendarClock, Repeat, IndianRupee, FileText,
  BadgeIndianRupee, Gift, Megaphone, Star, FileSpreadsheet, CalendarRange, Printer, DatabaseBackup, Plug,
  HeartPulse, Activity, ShieldCheck, Blocks, Settings, Shield, LayoutGrid, Sparkles, PlusCircle, ArrowUpDown, Stethoscope, UserPlus,
} from 'lucide-react';
import { ROUTE_MODULES } from './moduleAccess';
import { POS_OPERATIONS } from './posOperations';

const pos = (key, label, icon, moduleSlug, keywords = '') => ({
  path: `/pos-admin/${key}`, label, icon, moduleSlug: moduleSlug ?? POS_OPERATIONS[key]?.module, keywords,
});

// One place that decides what the sidebar, the quick search and page titles call every screen.
// Groups follow how a restaurant owner or Taskoora staff think about work, not how the data is stored.
export const NAV_GROUPS = [
  {
    id: 'home', label: 'Home', items: [
      { path: '/', label: 'Overview', icon: LayoutDashboard, keywords: 'home dashboard today' },
      { path: '/control-center', label: 'Control Center', icon: Store, keywords: 'all modules revenue' },
    ],
  },
  {
    id: 'customers', label: 'Taskoora customers', staffOnly: true, items: [
      { path: '/businesses', label: 'Businesses', icon: Building2, keywords: 'restaurants accounts tenants' },
      { path: '/new-business', label: 'Add a restaurant', icon: PlusCircle, permission: 'businesses.write', keywords: 'new create onboard signup wizard' },
      { path: '/clients', label: 'Owner contacts', icon: Users, keywords: 'owners clients people' },
      { path: '/plans', label: 'Plans & pricing', icon: CreditCard, keywords: 'price tier starter pro business' },
      { path: '/change-plan', label: 'Change a plan', icon: ArrowUpDown, permission: 'subscriptions.write', keywords: 'upgrade downgrade switch plan' },
      { path: '/subscriptions', label: 'Subscriptions', icon: Receipt, moduleSlug: ROUTE_MODULES['/subscriptions'], keywords: 'billing trial renew payment' },
      { path: '/business-control', label: 'Features & limits', icon: SlidersHorizontal, permission: 'subscriptions.read', keywords: 'business control override addon switch feature' },
    ],
  },
  {
    id: 'sales', label: 'Sales & payments', items: [
      pos('sales-orders', 'Orders', ShoppingBag, 'pos', 'pos orders sales'),
      pos('bills', 'Bills & invoices', Receipt, 'billing', 'invoice gst'),
      pos('payments', 'Payments', Banknote, 'payments', 'upi card cash'),
      pos('cashier-shifts', 'Cashier shifts & cash', Wallet, undefined, 'till drawer shift close cash'),
      pos('discounts-coupons', 'Discounts & coupons', Tags, 'discounts_coupons'),
      pos('menu-pricing', 'Happy hours & pricing', Sparkles),
      pos('taxes-charges', 'Taxes & charges', Percent, 'taxes_charges', 'gst service charge'),
      pos('payment-gateway', 'Payment gateway', BadgeIndianRupee, undefined, 'razorpay online payment'),
    ],
  },
  {
    id: 'menu', label: 'Menu & stock', items: [
      { path: '/products', label: 'Menu items', icon: Package, moduleSlug: ROUTE_MODULES['/products'], keywords: 'products dishes items' },
      pos('inventory', 'Stock', Boxes, 'inventory', 'inventory raw material'),
      pos('inventory-batches', 'Batches & expiry', Layers),
      pos('suppliers-purchasing', 'Suppliers & purchases', Truck, 'suppliers_purchasing', 'purchase order vendor'),
      pos('central-kitchen', 'Central kitchen', ChefHat),
      pos('expenses', 'Expenses', HandCoins, 'expenses'),
    ],
  },
  {
    id: 'floor', label: 'Restaurant floor', items: [
      { path: '/outlets', label: 'Outlets', icon: MapPin, moduleSlug: ROUTE_MODULES['/outlets'], keywords: 'branches locations stores' },
      pos('tables', 'Tables', Table2, 'tables'),
      pos('dining-areas', 'Dining areas', LayoutGrid, undefined, 'sections floor zones'),
      pos('reservations', 'Reservations', CalendarDays, 'reservations', 'booking'),
      pos('kitchen-kot', 'Kitchen tickets (KOT)', ChefHat, 'kitchen', 'kot kitchen order'),
      pos('qr-ordering', 'QR ordering', QrCode, 'tables', 'scan order table'),
      pos('qr-links', 'QR Studio codes', QrCode),
      pos('qr-link-scans', 'QR scans', QrCode),
      pos('qr-brands', 'QR menu branding', QrCode),
      pos('table-assistance', 'Waiter calls', BellRing, undefined, 'table assistance call waiter'),
      pos('guest-feedback', 'Guest feedback', MessageSquare, undefined, 'reviews rating'),
    ],
  },
  {
    id: 'staff', label: 'Staff & payroll', items: [
      { path: '/users', label: 'Users & roles', icon: Shield, moduleSlug: ROUTE_MODULES['/users'], keywords: 'login access permission' },
      pos('staff-shifts', 'Staff', UserRound, 'staff', 'employees team'),
      pos('attendance', 'Attendance', CalendarClock, undefined, 'clock in out'),
      pos('shift-swaps', 'Shift swaps', Repeat),
      pos('payroll', 'Payroll runs', IndianRupee, undefined, 'salary'),
      pos('payslips', 'Payslips', FileText, undefined, 'salary slip'),
      pos('pay-profiles', 'Pay profiles', FileText, undefined, 'pf esi bank salary'),
      pos('tips', 'Tips', HandCoins),
      pos('tip-payouts', 'Tip payouts', HandCoins),
      pos('role-permissions', 'POS permissions', ShieldCheck, 'users_roles', 'role access'),
    ],
  },
  {
    id: 'guests', label: 'Customers & marketing', items: [
      pos('customers', 'Customers', Users, 'customers', 'crm guests'),
      pos('customer-profiles', 'Loyalty members', Star, undefined, 'loyalty points profile'),
      pos('loyalty-ledger', 'Loyalty points history', Star),
      pos('gift-cards', 'Gift cards', Gift),
      pos('gift-card-transactions', 'Gift card history', Gift),
      pos('marketing', 'Campaigns', Megaphone, undefined, 'whatsapp sms marketing'),
      pos('marketing-delivery', 'Campaign delivery', Megaphone),
      pos('marketing-templates', 'Message templates', MessageSquare, undefined, 'whatsapp sms dlt'),
      pos('marketing-config', 'WhatsApp & SMS setup', MessageSquare),
    ],
  },
  {
    id: 'reports', label: 'Reports', items: [
      pos('reports-analytics', 'Sales reports', FileSpreadsheet, 'analytics', 'analytics report'),
      pos('report-schedules', 'Scheduled reports', CalendarRange, undefined, 'email report daily'),
    ],
  },
  {
    id: 'system', label: 'Devices & system', items: [
      pos('hardware-printers', 'Printers', Printer, 'hardware_printers', 'hardware device'),
      pos('printer-jobs', 'Print jobs', Printer),
      pos('backup-status', 'Backups', DatabaseBackup),
      { path: '/pos-checkup', label: 'POS check-up', icon: Stethoscope, keywords: 'problem fix not syncing diagnose doctor broken' },
      { path: '/pos-bridge', label: 'POS connection', icon: Plug, moduleSlug: ROUTE_MODULES['/pos-bridge'], keywords: 'bridge sync refresh' },
      { path: '/team', label: 'Taskoora team', icon: UserPlus, permission: 'team.manage', keywords: 'staff invite people employees add account users colleagues' },
      { path: '/system-health', label: 'System health', icon: HeartPulse, permission: 'audit.read', keywords: 'queues jobs status' },
      { path: '/audit-logs', label: 'Activity log', icon: Activity, moduleSlug: ROUTE_MODULES['/audit-logs'], keywords: 'audit history who changed' },
      pos('audit-security', 'POS security log', ShieldCheck, 'audit_security'),
      { path: '/modules', label: 'Modules', icon: Blocks },
      // Integrations and Feature flags are hidden until something acts on them: today they only store settings.
      { path: '/settings', label: 'Settings', icon: Settings, moduleSlug: ROUTE_MODULES['/settings'] },
    ],
  },
];

export const ALL_NAV_ITEMS = NAV_GROUPS.flatMap(group => group.items.map(item => ({ ...item, group: group.id, groupLabel: group.label })));

export function groupForPath(pathname) {
  const match = ALL_NAV_ITEMS
    .filter(item => pathname === item.path || (item.path !== '/' && pathname.startsWith(`${item.path}/`)))
    .sort((a, b) => b.path.length - a.path.length)[0];
  return match?.group || null;
}

export function matchesSearch(item, query) {
  const words = String(query || '').toLowerCase().trim().split(/\s+/).filter(Boolean);
  const text = `${item.label} ${item.groupLabel || ''} ${item.keywords || ''}`.toLowerCase();
  return words.every(word => text.includes(word));
}

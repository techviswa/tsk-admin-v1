// Column values come from the source snapshot, not separately editable AdminCore records.
export const POS_OPERATIONS = {
  'tip-payouts': { title: 'Tip Payouts', module: 'staff', columns: [['Staff', 'userName'], ['Amount', 'amount', 'money'], ['Period from', 'periodFrom', 'date'], ['Period to', 'periodTo', 'date'], ['Method', 'method']] },
  payslips: { title: 'Payslips', module: 'staff', columns: [['Staff', 'userName'], ['Run', 'runId'], ['Gross', 'gross', 'money'], ['Deductions', 'totalDeductions', 'money'], ['Net pay', 'netPay', 'money'], ['Paid', 'paidAt', 'date']] },
  'loyalty-ledger': { title: 'Loyalty Ledger', module: 'customers', columns: [['Customer ID', 'customerId'], ['Type', 'type'], ['Points', 'points'], ['Balance', 'balanceAfter'], ['Bill ID', 'billId']] },
  'gift-card-transactions': { title: 'Gift Card Transactions', module: 'customers', columns: [['Card ID', 'giftCardId'], ['Type', 'type'], ['Amount', 'amount', 'money'], ['Balance', 'balanceAfter', 'money'], ['Bill ID', 'billId']] },
  'marketing-delivery': { title: 'Marketing Delivery', module: 'customers', columns: [['Campaign ID', 'campaignId'], ['Customer ID', 'customerId'], ['Channel', 'channel'], ['Attempts', 'attempts'], ['Sent', 'sentAt', 'date'], ['Delivered', 'deliveredAt', 'date']] },
  attendance: { title: 'Attendance', module: 'staff', columns: [['Staff', 'userName'], ['Clock in', 'clockInAt', 'date'], ['Clock out', 'clockOutAt', 'date'], ['Source', 'source']] },
  tips: { title: 'Tips', module: 'staff', columns: [['Recipient', 'recipientName'], ['Amount', 'amount', 'money'], ['Source', 'source'], ['Method', 'method']] },
  payroll: { title: 'Payroll', module: 'staff', columns: [['Run', 'label'], ['Period from', 'periodFrom', 'date'], ['Period to', 'periodTo', 'date'], ['Payslips', 'payslip_count']] },
  'customer-profiles': { title: 'Customer Profiles & Loyalty', module: 'customers', columns: [['Name', 'name'], ['Phone', 'phone'], ['Visits', 'visitCount'], ['Loyalty points', 'loyaltyPoints'], ['Total spend', 'totalSpent', 'money']] },
  'gift-cards': { title: 'Gift Cards', module: 'customers', columns: [['Card', 'masked_code'], ['Recipient', 'recipientName'], ['Initial value', 'initialValue', 'money'], ['Balance', 'balance', 'money'], ['Expires', 'expiresAt', 'date']] },
  marketing: { title: 'Marketing', module: 'customers', columns: [['Campaign', 'name'], ['Channel', 'channel'], ['Type', 'kind'], ['Scheduled', 'scheduledAt', 'date']] },
  'menu-pricing': { title: 'Menu Pricing / Happy Hours', module: 'products', columns: [['Rule', 'name'], ['Discount', 'discountType'], ['Value', 'value'], ['Time zone', 'timezone']] },
  'guest-feedback': { title: 'Guest Feedback', module: 'analytics', columns: [['Guest', 'customerName'], ['Rating', 'rating'], ['Comment', 'comment'], ['Received', 'createdAt', 'date']] },
  'table-assistance': { title: 'Table Assistance', module: 'tables', columns: [['Table', 'table_name'], ['Request', 'kind'], ['Assigned to', 'assignee_name'], ['Requested', 'created_at', 'date']] },
  'qr-ordering': { title: 'QR Ordering', module: 'tables', columns: [['Record', 'title'], ['Type', 'resource_type'], ['Table', 'table_name'], ['Opened', 'opened_at', 'date'], ['Scans', 'scan_count']] },
  'central-kitchen': { title: 'Central Kitchen', module: 'inventory', columns: [['Record', 'title'], ['Type', 'resource_type'], ['Outlet', 'outlet_name'], ['Amount', 'amount', 'money']] },
  'cashier-shifts': { title: 'Cashier Shifts', module: 'billing', columns: [['Opened by', 'opened_by_name'], ['Opened', 'opened_at', 'date'], ['Closed', 'closed_at', 'date'], ['Opening cash', 'opening_cash', 'money'], ['Expected cash', 'expected_cash', 'money'], ['Closing cash', 'closing_cash', 'money'], ['Difference', 'variance', 'money']] },
  'shift-swaps': { title: 'Shift Swaps', module: 'staff', columns: [['Requested by', 'requester_name'], ['Swap with', 'target_staff_name'], ['For', 'requested_for', 'date'], ['Note', 'note'], ['Decided', 'decided_at', 'date']] },
  'inventory-batches': { title: 'Inventory Batches', module: 'inventory', columns: [['Batch', 'batch_no'], ['SKU', 'sku'], ['Quantity', 'quantity', 'quantity'], ['Unit cost', 'unit_cost', 'money'], ['Expires', 'expiry_date', 'date']] },
  'qr-links': { title: 'QR Studio Links', module: 'qr_codes', columns: [['Name', 'name'], ['Type', 'kind'], ['Scans', 'scan_count'], ['Last scanned', 'last_scanned_at', 'date']] },
  'qr-link-scans': { title: 'QR Scans', module: 'qr_codes', columns: [['QR link', 'title'], ['Scanned', 'scanned_at', 'date']] },
  'qr-brands': { title: 'QR Menu Branding', module: 'qr_codes', columns: [['Brand', 'title'], ['Accent', 'accent'], ['Welcome text', 'welcome'], ['Logo', 'has_logo'], ['Cover', 'has_cover']] },
  'dining-areas': { title: 'Dining Areas', module: 'tables', columns: [['Area', 'name'], ['Code', 'code'], ['Tables', 'table_count'], ['Order', 'sort_order']] },
  'payment-gateway': { title: 'Payment Gateway', module: 'payments', columns: [['Provider', 'provider'], ['Enabled', 'enabled'], ['Mode', 'mode'], ['Key ends with', 'key_id_last4'], ['Secret set', 'key_secret_set'], ['Webhook secret set', 'webhook_secret_set'], ['Last event', 'last_event_at', 'date']] },
  'marketing-templates': { title: 'Marketing Templates', module: 'customers', columns: [['Name', 'name'], ['Channel', 'channel'], ['Language', 'language'], ['DLT template', 'dlt_template_id']] },
  'marketing-config': { title: 'Marketing Channels', module: 'customers', columns: [['WhatsApp on', 'whatsapp_enabled'], ['WhatsApp set up', 'whatsapp_configured'], ['SMS on', 'sms_enabled'], ['SMS provider', 'sms_provider'], ['Sender ID', 'sms_sender_id'], ['Weekly cap', 'weekly_cap']] },
  'pay-profiles': { title: 'Pay Profiles', module: 'staff', columns: [['Staff', 'user_name'], ['Pay type', 'pay_type'], ['PF', 'pf_enabled'], ['ESI', 'esi_enabled'], ['Statutory IDs complete', 'statutory_ids_complete'], ['Bank details complete', 'bank_details_complete']] },
  'report-schedules': { title: 'Report Schedules', module: 'analytics', columns: [['Report', 'title'], ['Format', 'format'], ['Frequency', 'frequency'], ['Recipients', 'recipient_count'], ['Last run', 'last_run_at', 'date'], ['Last result', 'last_status']] },
  'printer-jobs': { title: 'Printer Jobs', module: 'hardware_printers', columns: [['Job', 'title'], ['Copies', 'copies'], ['Error', 'error'], ['Created', 'created_at', 'date'], ['Completed', 'completed_at', 'date']] },
  'backup-status': { title: 'Backup Status', module: 'audit_security', columns: [['Backup', 'title'], ['Last success', 'last_success_at', 'date'], ['Verified', 'last_verified'], ['Size (bytes)', 'last_bytes'], ['Last failure', 'last_failure_at', 'date'], ['Error', 'last_error']] },
};

// What each area is, in the owner's words, and what to do when it is empty.
export const POS_AREA_HELP = {
  'tip-payouts': ['Tips paid out to staff.', 'Tip payouts recorded in the POS appear here.'],
  payslips: ['Monthly payslips generated by POS payroll.', 'Run payroll in the POS to create payslips.'],
  'loyalty-ledger': ['Every loyalty point earned or redeemed.', 'Points appear once guests start earning on bills.'],
  'gift-card-transactions': ['Gift card sales, redemptions and refunds.', 'Sell or redeem a gift card in the POS to see it here.'],
  'marketing-delivery': ['Delivery status of each campaign message.', 'Send a campaign from the POS to see delivery results.'],
  attendance: ['Staff clock-in and clock-out times.', 'Staff attendance appears once people clock in on the POS.'],
  tips: ['Tips received on bills.', 'Tips added at billing time appear here.'],
  payroll: ['Payroll runs and their status.', 'Start a payroll run in the POS to see it here.'],
  'customer-profiles': ['Guests enrolled in loyalty, with visits and spend.', 'Guests appear once they are added at billing.'],
  'gift-cards': ['Gift cards issued and their balances.', 'Issue a gift card in the POS to see it here.'],
  marketing: ['WhatsApp and SMS campaigns.', 'Create a campaign in the POS marketing screen.'],
  'menu-pricing': ['Happy hours and time-based prices.', 'Set up a happy hour in the POS to see it here.'],
  'guest-feedback': ['Ratings and comments from guests.', 'Feedback appears once guests rate their visit.'],
  'table-assistance': ['Waiter calls made from the table QR.', 'Requests appear when guests tap “call waiter”.'],
  'qr-ordering': ['Orders and sessions started from table QR codes.', 'QR orders appear once guests order from a table.'],
  'central-kitchen': ['Central kitchen production and transfers to outlets.', 'Central kitchen activity appears here once used.'],
  'cashier-shifts': ['Each till shift: opening cash, expected cash, counted cash and the difference.', 'Open and close a shift on the POS billing screen.'],
  'shift-swaps': ['Requests from staff to swap shifts, and decisions.', 'Swap requests made in the POS staff app appear here.'],
  'inventory-batches': ['Stock batches with expiry dates. Near-expiry and expired batches are highlighted.', 'Receive stock with a batch number in the POS to track expiry.'],
  'qr-links': ['Smart QR codes (menu, offer, review, contact card) and how often each is scanned.', 'Create a QR code in POS QR Studio.'],
  'qr-link-scans': ['Every scan of a QR Studio code.', 'Scans appear once guests scan a QR Studio code.'],
  'qr-brands': ['How the QR guest menu looks: colours, welcome text, logo.', 'Brand the guest menu in POS QR Studio.'],
  'dining-areas': ['Sections of the restaurant (e.g. AC hall, rooftop) and their tables.', 'Add dining areas in the POS table settings.'],
  'payment-gateway': ['Online payment setup (Razorpay): on or off, test or live. Keys are never shown.', 'Connect Razorpay in the POS settings.'],
  'marketing-templates': ['Approved WhatsApp and SMS message templates.', 'Add a template in the POS marketing settings.'],
  'marketing-config': ['Whether WhatsApp and SMS sending are set up. Secrets are never shown.', 'Set up WhatsApp or SMS in the POS marketing settings.'],
  'pay-profiles': ['Salary setup per staff member: pay type, PF/ESI, whether documents are complete.', 'Add pay details for staff in POS payroll.'],
  'report-schedules': ['Reports emailed automatically, and whether the last one was sent.', 'Schedule a report from the POS reports screen.'],
  'printer-jobs': ['Bills and kitchen tickets sent to printers, and any that failed.', 'Print jobs appear once the POS prints.'],
  'backup-status': ['Nightly off-site backup of this business’s POS data.', 'Backups appear after the first nightly run.'],
};

const STATUS_TONES = {
  good: ['active', 'paid', 'completed', 'closed', 'approved', 'enabled', 'verified', 'delivered', 'sent', 'read', 'resolved', 'finalized', 'success', 'synced', 'received', 'recorded', 'issue', 'earn', 'clocked_in'],
  warn: ['pending', 'open', 'draft', 'queued', 'printing', 'sending', 'scheduled', 'near_expiry', 'incomplete', 'partial', 'pending_payment', 'paused', 'accepted', 'unpaid', 'retrying'],
  bad: ['failed', 'expired', 'void', 'cancelled', 'rejected', 'blocked', 'depleted', 'never', 'refunded', 'anonymized'],
};
const TONE_CLASSES = {
  good: 'bg-emerald-50 text-emerald-700 border-emerald-200',
  warn: 'bg-amber-50 text-amber-800 border-amber-200',
  bad: 'bg-red-50 text-red-700 border-red-200',
  none: 'bg-zinc-50 text-zinc-600 border-zinc-200',
};
const STATUS_WORDS = { near_expiry: 'Expiring soon', pending_payment: 'Awaiting payment', clocked_in: 'On shift', not_provided: 'Not provided by POS', never: 'Never run', reverse_earn: 'Earn reversed', reverse_redeem: 'Redeem reversed' };

export function statusDisplay(status) {
  const key = String(status || '').toLowerCase();
  const tone = Object.keys(STATUS_TONES).find(name => STATUS_TONES[name].includes(key)) || 'none';
  const text = STATUS_WORDS[key] || (key ? key.replace(/_/g, ' ').replace(/^./, c => c.toUpperCase()) : 'Unknown');
  return { text, className: TONE_CLASSES[tone] };
}

export function sourceValue(record, key) {
  return record.metadata?.[key] ?? record[key];
}

export const fieldLabel = key => key.replace(/_/g, ' ').replace(/([a-z])([A-Z])/g, '$1 $2').replace(/^./, letter => letter.toUpperCase());
export const entityLabel = key => String(key || '').startsWith('pos_bridge:') ? `POS: ${POS_OPERATIONS[key.slice(11)]?.title || fieldLabel(key.slice(11).replace(/-/g, ' '))}` : fieldLabel(key || 'activity');
export const recordCurrency = record => record?.metadata?.currency || record?.currency || null;

// Words that are written in capitals, and codes from the POS turned into plain words.
const ACRONYMS = { qr: 'QR', csv: 'CSV', pdf: 'PDF', upi: 'UPI', gst: 'GST', kot: 'KOT', sms: 'SMS', pos: 'POS', id: 'ID', hsn: 'HSN', ac: 'AC' };
export function mergeRupees(rows, keyField) {
  const merged = new Map();
  for (const row of rows || []) {
    const currency = !row.currency || row.currency === 'unspecified' ? 'INR' : row.currency;
    const key = `${keyField ? row[keyField] : ''}|${currency}`;
    const prior = merged.get(key);
    merged.set(key, prior
      ? { ...prior, amount: prior.amount == null || row.amount == null ? null : prior.amount + row.amount, count: (prior.count || 0) + (row.count || 0) }
      : { ...row, currency });
  }
  return [...merged.values()];
}

export function readableText(value) {
  const text = String(value);
  // Long internal IDs (e.g. "cmwwrm7wd0001dw3ou7b5oylz") are shortened to their last characters.
  if (/^c[a-z0-9]{20,30}$/.test(text) || /^[a-f0-9]{24}$/.test(text)) return `#${text.slice(-6)}`;
  if (/^[a-z]+(_[a-z0-9]+)+$/.test(text) || /^[a-z]{2,14}$/.test(text)) {
    const words = text.split('_').map(word => ACRONYMS[word] || word);
    const joined = words.join(' ');
    return ACRONYMS[words[0]] ? joined : joined.replace(/^./, c => c.toUpperCase());
  }
  return text;
}

export function displayValue(value, format, currency) {
  if (value === null || value === undefined || value === '') return '—';
  if (format === 'date') {
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? String(value) : date.toLocaleString('en-IN', { dateStyle: 'medium', timeStyle: 'short' });
  }
  if (format === 'money') {
    if (typeof value === 'boolean' || !Number.isFinite(Number(value))) return 'Amount unavailable';
    const amount = Number(value).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    // Taskoora restaurants bill in rupees; a missing currency means INR.
    if (!currency || currency === 'INR' || !/^[A-Z]{3}$/.test(currency)) return `₹${amount}`;
    return `${amount} ${currency}`;
  }
  if (format === 'quantity') return Number.isFinite(Number(value)) ? Number(value).toLocaleString('en-IN', { maximumFractionDigits: 6 }) : 'Quantity unavailable';
  if (Array.isArray(value)) return value.map(item => displayValue(item)).join(', ');
  if (typeof value === 'object') return Object.entries(value).filter(([key]) => !/token|secret|password|session_key|bank|pin/i.test(key)).map(([key, item]) => `${displayValue(key)}: ${displayValue(item)}`).join('; ');
  if (typeof value === 'boolean') return value ? 'Yes' : 'No';
  // POS codes such as "pending_confirmation" read as "Pending confirmation".
  if (typeof value === 'string') return readableText(value);
  return String(value);
}

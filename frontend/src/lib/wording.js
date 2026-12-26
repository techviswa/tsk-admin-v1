// Plain words for values that come from the server as codes.

export const ACTION_WORDS = {
  created: 'Created', updated: 'Updated', deleted: 'Deleted', status_changed: 'Changed status',
  sync_failed: 'Could not refresh', pos_features_changed: 'Changed POS switches', ran: 'Ran',
  login: 'Signed in', logout: 'Signed out', synced: 'Refreshed from POS', assigned: 'Assigned', unassigned: 'Removed',
  cancelled: 'Cancelled', activated: 'Activated', suspended: 'Suspended',
};
export const actionLabel = action => ACTION_WORDS[action] || String(action || 'Changed').replace(/_/g, ' ').replace(/^./, c => c.toUpperCase());

export const SUBSCRIPTION_STATUS_WORDS = {
  active: 'Paying', trial: 'On trial', trialing: 'On trial', renewal: 'Renewing', past_due: 'Payment overdue',
  suspended: 'Suspended', expired: 'Expired', cancelled: 'Cancelled', pending_payment: 'Awaiting payment',
};
// Plan codes stay as they are in the database; staff see the names the POS and the website use.
export const PLAN_WORDS = { free: 'Free', starter: 'Starter', pro: 'Growth', growth: 'Growth', business: 'Enterprise', enterprise: 'Enterprise' };
export const planLabel = slug => PLAN_WORDS[String(slug || '').toLowerCase()] || slug || '—';

export const subscriptionStatusLabel = status => SUBSCRIPTION_STATUS_WORDS[status] || String(status || 'No subscription').replace(/_/g, ' ');

const FIELD_WORDS = {
  plan_id: 'Plan', plan_slug: 'Plan', billing_cycle: 'Billing', status: 'Status', name: 'Name', email: 'Email', role: 'Role',
  reason: 'Reason', feature_code: 'Feature', limit_code: 'Limit', value: 'Value', enabled: 'On', quantity: 'Quantity',
  pricing: 'Price', trial_days: 'Trial days', current_period_end: 'Period ends', changed: 'Changes', request_id: 'Reference',
};
const fieldLabel = key => FIELD_WORDS[key] || key.replace(/_/g, ' ').replace(/^./, c => c.toUpperCase());
const short = value => {
  if (value === null || value === undefined || value === '') return '—';
  if (typeof value === 'boolean') return value ? 'Yes' : 'No';
  if (Array.isArray(value)) return value.length ? value.map(short).join(', ') : 'none';
  if (typeof value === 'object') return Object.entries(value).map(([k, v]) => `${fieldLabel(k)} ${short(v)}`).join(', ');
  const text = String(value);
  return text.length > 80 ? `${text.slice(0, 80)}…` : text;
};
const HIDDEN = new Set(['before', 'updated_at', 'created_at', 'id', 'password', 'password_hash', 'token']);

// "Status: trial → active" for edits that recorded a "before"; "Reason: Kitchen refit" otherwise.
export function describeChanges(details) {
  if (!details || typeof details !== 'object') return [];
  const before = details.before && typeof details.before === 'object' ? details.before : null;
  return Object.entries(details)
    .filter(([key]) => !HIDDEN.has(key))
    .map(([key, value]) => (before && key in before && JSON.stringify(before[key]) !== JSON.stringify(value)
      ? `${fieldLabel(key)}: ${short(before[key])} → ${short(value)}`
      : `${fieldLabel(key)}: ${short(value)}`))
    .slice(0, 8);
}

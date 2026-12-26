import React, { act } from 'react';
import { createRoot } from 'react-dom/client';
import api from '@/lib/api';
import { diagnose } from './PosCheckupPage';
import NewBusinessWizard, { passwordProblem } from './NewBusinessWizard';
import ChangePlanPage from './ChangePlanPage';

jest.mock('react-router-dom', () => ({ Link: ({ to, children }) => <a href={to}>{children}</a>, useNavigate: () => jest.fn() }), { virtual: true });
jest.mock('@/lib/api', () => ({ __esModule: true, default: { get: jest.fn(), post: jest.fn(), put: jest.fn() }, formatApiError: String }));
jest.mock('@/contexts/AuthContext', () => ({ useAuth: () => ({ user: { platform_permissions: ['*'] } }) }));
jest.mock('@/components/layout/DashboardLayout', () => ({ useBusiness: () => ({ businesses: [{ id: 'b1', name: 'Cafe' }], selectedBusiness: { id: 'b1', name: 'Cafe' }, refreshBusinesses: jest.fn(), selectBusiness: jest.fn() }) }));
jest.mock('sonner', () => ({ toast: { success: jest.fn(), error: jest.fn(), info: jest.fn() } }));

const linked = { id: 'b1', pos_external_id: 'x', pos_tenant_id: 't', pos_connection_state: 'connected' };

describe('POS check-up', () => {
  test('a healthy business passes every check', () => {
    const checks = diagnose({ business: linked, connection: { configured: true },
      control: { desired: { plan: 'enterprise' }, in_sync: true, live: { available: true, plan_name: 'Enterprise' } },
      resources: [{ label: 'Bills', last_sync: { status: 'success' } }, { label: 'Webhooks', last_sync: { status: 'not_provided' } }],
      switches: { available: true } });
    expect(checks.every(c => c.state === 'ok')).toBe(true);
  });

  test('a sleeping POS and failed areas say what is wrong and offer the fix', () => {
    const checks = diagnose({ business: linked, connection: { configured: true },
      control: { desired: { plan: 'growth' }, in_sync: null, live: { available: false, reason: 'The POS did not answer' } },
      resources: [{ label: 'Bills', last_sync: { status: 'failed' } }], switches: null });
    const byId = Object.fromEntries(checks.map(c => [c.id, c]));
    expect(byId.reach.state).toBe('fail');
    expect(byId.reach.fix.action).toBe('recheck');
    expect(byId.plan.state).toBe('skip');
    expect(byId.areas.text).toContain('Bills');
    expect(byId.areas.fix.action).toBe('syncAll');
  });

  test('an unlinked business stops early and points to Businesses', () => {
    const checks = diagnose({ business: { id: 'b1', pos_provisioning_status: 'failed', pos_provisioning_error: '503 Service Unavailable' }, connection: { configured: true } });
    expect(checks.at(-1).id).toBe('link');
    expect(checks.at(-1).text).toContain("didn't answer");
    expect(checks.at(-1).fix.to).toBe('/businesses');
  });

  test('a plan stuck on its way offers to send it now', () => {
    const checks = diagnose({ business: linked, connection: { configured: true },
      control: { desired: { plan: 'growth' }, in_sync: false, live: { available: true }, delivery: { status: 'failed', last_error: { message: '502 Bad Gateway' } } },
      resources: [], switches: { available: true } });
    const plan = checks.find(c => c.id === 'plan');
    expect(plan.state).toBe('fail');
    expect(plan.fix.action).toBe('resend');
  });
});

test('owner passwords need length and a mix of letters and numbers', () => {
  expect(passwordProblem('')).toBeTruthy();
  expect(passwordProblem('abc1')).toMatch(/8 characters/);
  expect(passwordProblem('abcdefgh')).toMatch(/letters and numbers/);
  expect(passwordProblem('cafe2026x')).toBe('');
});

let root, element;
beforeEach(() => { global.IS_REACT_ACT_ENVIRONMENT = true; jest.clearAllMocks(); element = document.createElement('div'); document.body.appendChild(element); root = createRoot(element); });
afterEach(async () => { await act(async () => root.unmount()); element.remove(); });
const click = async (el) => act(async () => el.click());
const type = async (el, value) => act(async () => {
  Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set.call(el, value);
  el.dispatchEvent(new Event('input', { bubbles: true }));
});
const button = (text) => [...element.querySelectorAll('button')].find(b => b.textContent.includes(text));

test('the wizard will not move on until a step is complete, then creates business and plan', async () => {
  api.get.mockImplementation(url => Promise.resolve({ data: url === '/plans'
    ? [{ id: 'p1', name: 'Starter', slug: 'starter', pricing: { monthly: 999 }, trial_days: 14, pos_plan: 'starter' }]
    : { pos_provisioning_status: 'pending' } }));
  api.post.mockImplementation(url => Promise.resolve({ data: url === '/businesses' ? { id: 'new1', name: 'Dosa Hut' } : {} }));
  await act(async () => root.render(<NewBusinessWizard />));
  await click(button('Continue'));
  expect(element.textContent).toContain('Business name');
  await type(element.querySelector('#nb-name'), 'Dosa Hut');
  await click(button('Continue'));
  await click(button('Continue'));
  await type(element.querySelector('#nb-owner'), 'Ravi');
  await type(element.querySelector('#nb-email'), 'ravi@dosahut.in');
  await type(element.querySelector('#nb-pass'), 'short');
  await click(button('Continue'));
  expect(element.querySelector('#nb-pass')).not.toBeNull();
  await type(element.querySelector('#nb-pass'), 'dosahut2026');
  await click(button('Continue'));
  expect(element.textContent).toContain('₹999/month');
  await click(button('Continue'));
  expect(element.querySelector('[data-testid="new-business-review"]').textContent).toContain('Ravi · ravi@dosahut.in');
  await click(button('Create Dosa Hut'));
  expect(api.post).toHaveBeenCalledWith('/businesses', expect.objectContaining({ name: 'Dosa Hut', owner_email: 'ravi@dosahut.in', owner_password: 'dosahut2026' }));
  expect(api.post).toHaveBeenCalledWith('/subscriptions', { business_id: 'new1', plan_id: 'p1', status: 'trial', billing_cycle: 'monthly' });
  expect(element.textContent).toContain('Business saved in AdminCore');
});

test('with pay before access, the wizard says the POS stays closed and offers a payment link', async () => {
  api.get.mockImplementation(url => Promise.resolve({ data: url === '/plans'
    ? [{ id: 'p1', name: 'Starter', slug: 'starter', pricing: { monthly: 999 }, trial_days: 14, pos_plan: 'starter' }]
    : url === '/auth/config' ? { payment_before_access: true, trial_access_fee: 9 } : { pos_provisioning_status: 'pending' } }));
  api.post.mockImplementation(url => Promise.resolve({ data: url === '/businesses' ? { id: 'new1', name: 'Dosa Hut' }
    : url === '/subscriptions' ? { id: 's9', status: 'pending_payment', awaiting_payment: { kind: 'trial', amount: 9 } }
    : { short_url: 'https://rzp.io/rzp/first' } }));
  await act(async () => root.render(<NewBusinessWizard />));
  await type(element.querySelector('#nb-name'), 'Dosa Hut');
  await click(button('Continue'));
  await click(button('Continue'));
  await type(element.querySelector('#nb-owner'), 'Ravi');
  await type(element.querySelector('#nb-email'), 'ravi@dosahut.in');
  await type(element.querySelector('#nb-pass'), 'dosahut2026');
  await click(button('Continue'));
  expect(button('Trial, ₹9 to start')).toBeTruthy();
  expect(button('Paid plan, first payment before access')).toBeTruthy();
  expect(element.querySelector('[data-testid="pay-first-note"]').textContent).toContain('stays closed until the first payment');
  await click(button('Continue'));
  expect(element.querySelector('[data-testid="new-business-review"]').textContent).toContain('trial, ₹9 to start');
  await click(button('Create Dosa Hut'));
  expect(element.textContent).toContain('The POS stays closed until ₹9 is received');
  expect(button('Record a payment')).toBeTruthy();
  expect(button('Give access without payment')).toBeTruthy();
  await click(button('Send a payment link'));
  expect(api.post).toHaveBeenCalledWith('/billing/checkout', { business_id: 'new1', plan_slug: 'starter', billing_cycle: 'monthly' });
  expect(element.querySelector('[data-testid="open-access-link-url"]').textContent).toContain('https://rzp.io/rzp/first');
});

test('the wizard asks for shop details, checks them, and sends what was filled in', async () => {
  api.get.mockImplementation(url => Promise.resolve({ data: url === '/plans'
    ? [{ id: 'p1', name: 'Starter', slug: 'starter', pricing: { monthly: 999 }, trial_days: 14, pos_plan: 'starter' }]
    : { pos_provisioning_status: 'pending' } }));
  api.post.mockImplementation(url => Promise.resolve({ data: url === '/businesses' ? { id: 'new1', name: 'Dosa Hut' } : {} }));
  await act(async () => root.render(<NewBusinessWizard />));
  await type(element.querySelector('#nb-name'), 'Dosa Hut');
  await click(button('Continue'));
  expect(element.querySelector('[data-testid="shop-details-fields"]')).not.toBeNull();
  await type(element.querySelector('#nb-shop-phone'), '98765 43210');
  await type(element.querySelector('#nb-shop-address'), '1 Main Road, Hyderabad');
  await type(element.querySelector('#nb-shop-gst'), 'WRONG');
  await click(button('Continue'));
  expect(element.querySelector('[data-testid="shop-details-problem"]').textContent).toContain('15 characters');
  expect(element.querySelector('#nb-owner')).toBeNull();
  await type(element.querySelector('#nb-shop-gst'), '36abcde1234f1z5');
  await click(button('Continue'));
  await type(element.querySelector('#nb-owner'), 'Ravi');
  await type(element.querySelector('#nb-email'), 'ravi@dosahut.in');
  await type(element.querySelector('#nb-pass'), 'dosahut2026');
  await click(button('Continue'));
  await click(button('Continue'));
  expect(element.querySelector('[data-testid="new-business-review"]').textContent).toContain('98765 43210');
  await click(button('Create Dosa Hut'));
  expect(api.post).toHaveBeenCalledWith('/businesses', expect.objectContaining({
    shop_details: { phone: '98765 43210', address: '1 Main Road, Hyderabad', gst: '36abcde1234f1z5' } }));
});

test('free access needs a reason, then opens the POS without recording money', async () => {
  const { FreeAccessDialog } = require('@/components/subscriptions/OpenAccess');
  const saved = jest.fn();
  api.post.mockResolvedValue({ data: { status: 'trial', trial_end: '2027-01-09T00:00:00+00:00' } });
  const sub = { id: 's9', business_id: 'b1', business_name: 'Dosa Hut', plan_id: 'p1', status: 'pending_payment', awaiting_payment: { kind: 'trial', amount: 9 } };
  await act(async () => root.render(<FreeAccessDialog sub={sub} plans={[{ id: 'p1', name: 'Starter', slug: 'starter', trial_days: 14 }]} onClose={jest.fn()} onSaved={saved} />));
  const open = () => [...document.body.querySelectorAll('button')].find(b => b.textContent.includes('Open the POS for free'));
  expect(open().disabled).toBe(true);
  await type(document.body.querySelector('#free-reason'), 'Launch partner');
  expect(open().disabled).toBe(false);
  await click(open());
  expect(api.post).toHaveBeenCalledWith('/subscriptions/s9/grant-access', { kind: 'trial', days: 14, reason: 'Launch partner' });
  expect(saved).toHaveBeenCalled();
});

test('changing a plan shows gains and losses before anything is saved', async () => {
  api.get.mockImplementation(url => Promise.resolve({ data: url === '/plans'
    ? [{ id: 'p2', name: 'Pro', slug: 'pro', pricing: { monthly: 2999 }, pos_plan: 'growth' }]
    : { current_plan: { id: 'p1', name: 'Starter' }, target_plan: { id: 'p2', name: 'Pro', pricing: {} }, subscription: { id: 's1', status: 'active' },
        gained: ['kot', 'qr-studio'], lost: [], kept: [], limits: [{ key: 'outlets', before: 1, after: 3 }], overrides_kept: 0, addons_kept: 0, pos_linked: true, available_in_pos: true } }));
  await act(async () => root.render(<ChangePlanPage />));
  await click(element.querySelector('[role="radio"]'));
  await click(button('See what changes'));
  const preview = element.querySelector('[data-testid="plan-preview"]').textContent;
  expect(preview).toContain('Kitchen (KOT)');
  expect(preview).toContain('Outlets: 1 → 3');
  expect(api.put).not.toHaveBeenCalled();
  await click(button('Switch to Pro'));
  expect(api.put).toHaveBeenCalledWith('/subscriptions/s1', { plan_id: 'p2', billing_cycle: 'monthly' });
});

test('a customer who pays automatically gets a payment link instead of a direct switch', async () => {
  const plans = [{ id: 'p2', name: 'Pro', slug: 'pro', pricing: { monthly: 2999 }, pos_plan: 'growth' }, { id: 'p3', name: 'Business', slug: 'business', pricing: { monthly: 0 }, pos_plan: 'enterprise' }];
  api.get.mockImplementation((url, options) => Promise.resolve({ data: url === '/plans' ? plans
    : { current_plan: { id: 'p1', name: 'Starter' }, target_plan: plans.find(p => p.id === options.params.plan_id), subscription: { id: 's1', status: 'active', billing_cycle: 'monthly', auto_pay: true },
        gained: [], lost: [], kept: [], limits: [], overrides_kept: 0, addons_kept: 0, pos_linked: true, available_in_pos: true } }));
  api.post.mockResolvedValue({ data: { short_url: 'https://rzp.io/rzp/abc' } });
  await act(async () => root.render(<ChangePlanPage />));
  await click(element.querySelectorAll('[role="radio"]')[1]);
  await click(button('See what changes'));
  expect(element.textContent).toContain('has no online price');
  expect(button('Create payment link').disabled).toBe(true);
  await click(button('Back'));
  await click(element.querySelectorAll('[role="radio"]')[0]);
  await click(button('See what changes'));
  expect(button('Switch to Pro')).toBeUndefined();
  await click(button('Create payment link'));
  expect(api.post).toHaveBeenCalledWith('/billing/checkout', { business_id: 'b1', plan_slug: 'pro', billing_cycle: 'monthly' });
  expect(api.put).not.toHaveBeenCalled();
  expect(element.querySelector('[data-testid="payment-link"]').textContent).toContain('https://rzp.io/rzp/abc');
  expect(element.textContent).not.toContain('Plan changed to');
});

test('an owner email that belongs to someone else is checked before moving on', async () => {
  let check = { status: 'not_allowed' };
  api.get.mockImplementation(url => Promise.resolve({ data: url === '/plans' ? [{ id: 'p1', name: 'Starter', slug: 'starter', pricing: { monthly: 999 }, pos_plan: 'starter' }]
    : url === '/businesses/owner-email-check' ? check : {} }));
  api.post.mockResolvedValue({ data: { id: 'new1' } });
  await act(async () => root.render(<NewBusinessWizard />));
  await type(element.querySelector('#nb-name'), 'Dosa Hut');
  await click(button('Continue'));
  await click(button('Continue'));
  await type(element.querySelector('#nb-owner'), 'Ravi');
  await type(element.querySelector('#nb-email'), 'ravi@dosahut.in');
  await type(element.querySelector('#nb-pass'), 'dosahut2026');
  await click(button('Continue'));
  expect(element.querySelector('[data-testid="owner-not-allowed"]')).not.toBeNull();
  expect(element.querySelector('#nb-email')).not.toBeNull();
  check = { status: 'existing_owner', owner_name: 'Ravi', businesses: ['Dosa Hut Main'] };
  await type(element.querySelector('#nb-email'), 'ravi@dosahut.com');
  await click(button('Continue'));
  expect(element.querySelector('[data-testid="owner-exists"]').textContent).toContain('Dosa Hut Main');
  expect(element.querySelector('#nb-email')).not.toBeNull();
  await click(element.querySelector('[data-testid="owner-exists"] input'));
  await click(button('Continue'));
  await click(button('Continue'));
  await click(button('Create Dosa Hut'));
  expect(api.post).toHaveBeenCalledWith('/businesses', expect.objectContaining({ owner_email: 'ravi@dosahut.com', confirm_existing_owner: true }));
});

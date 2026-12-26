import React, { act } from 'react';
import { createRoot } from 'react-dom/client';
import api from '@/lib/api';
import SubscriptionsPage from './SubscriptionsPage';

jest.mock('react-router-dom', () => ({ useNavigate: () => jest.fn() }), { virtual: true });
jest.mock('@/lib/api', () => ({ __esModule: true, default: { get: jest.fn(), post: jest.fn(), put: jest.fn() }, formatApiError: String }));
jest.mock('@/contexts/AuthContext', () => ({ useAuth: () => ({ user: { platform_permissions: ['*'] } }) }));
jest.mock('@/components/layout/DashboardLayout', () => ({ useBusiness: () => ({ businesses: [{ id: 'b1', name: 'Cafe' }] }) }));
jest.mock('sonner', () => ({ toast: { success: jest.fn(), error: jest.fn() } }));
// Render menu items directly; the real dropdown needs pointer events jsdom does not have.
jest.mock('@/components/ui/dropdown-menu', () => ({
  DropdownMenu: ({ children }) => <div>{children}</div>,
  DropdownMenuTrigger: () => null,
  DropdownMenuContent: ({ children }) => <div>{children}</div>,
  DropdownMenuItem: ({ children, onClick }) => <button type="button" onClick={onClick}>{children}</button>,
}));

const future = new Date(Date.now() + 20 * 86400000).toISOString();
let root, element;
beforeEach(() => {
  global.IS_REACT_ACT_ENVIRONMENT = true;
  jest.clearAllMocks();
  element = document.createElement('div'); document.body.appendChild(element); root = createRoot(element);
});
afterEach(async () => { await act(async () => root.unmount()); element.remove(); });
const buttonIn = (scope, text) => [...scope.querySelectorAll('button')].find(b => b.textContent.trim() === text);

test('cancelling a paid subscription keeps the paid time by default', async () => {
  api.get.mockImplementation(url => Promise.resolve({ data: url === '/subscriptions'
    ? [{ id: 's1', business_id: 'b1', business_name: 'Cafe', status: 'active', plan_name: 'Starter', billing_cycle: 'monthly', current_period_end: future, plan_pricing: { monthly: 999 } }]
    : url === '/plans' ? [] : {} }));
  api.post.mockResolvedValue({ data: { scheduled: true, ends_at: future } });
  await act(async () => root.render(<SubscriptionsPage />));
  await act(async () => buttonIn(element, 'Cancel').click());
  const dialog = document.querySelector('[data-testid="cancel-dialog"]');
  expect(dialog.textContent).toContain('They have paid until');
  await act(async () => buttonIn(dialog, 'End when paid time runs out').click());
  expect(api.post).toHaveBeenCalledWith('/subscriptions/s1/cancel', null, { params: { when: 'period_end' } });
});

test('a trial has no paid time, so the only choice is to cancel now', async () => {
  api.get.mockImplementation(url => Promise.resolve({ data: url === '/subscriptions'
    ? [{ id: 's2', business_id: 'b1', business_name: 'Cafe', status: 'trial', plan_name: 'Starter', billing_cycle: 'monthly', plan_pricing: {} }]
    : url === '/plans' ? [] : {} }));
  api.post.mockResolvedValue({ data: { scheduled: false } });
  await act(async () => root.render(<SubscriptionsPage />));
  await act(async () => buttonIn(element, 'Cancel').click());
  const dialog = document.querySelector('[data-testid="cancel-dialog"]');
  expect(buttonIn(dialog, 'End when paid time runs out')).toBeUndefined();
  await act(async () => buttonIn(dialog, 'Cancel subscription').click());
  expect(api.post).toHaveBeenCalledWith('/subscriptions/s2/cancel', null, { params: { when: 'now' } });
});

const setField = (input, value) => {
  const setter = Object.getOwnPropertyDescriptor(Object.getPrototypeOf(input), 'value').set;
  setter.call(input, value);
  input.dispatchEvent(new Event(input.tagName === 'SELECT' ? 'change' : 'input', { bubbles: true }));
};
const plans = [{ id: 'p-start', slug: 'starter', name: 'Starter', pricing: { monthly: 999, yearly: 9990 } }, { id: 'p-free', slug: 'free', name: 'Free', pricing: {} }];

test('recording a UPI payment renews from the current end date and shows a receipt number', async () => {
  const end = '2026-12-26T00:00:00+00:00';
  api.get.mockImplementation(url => Promise.resolve({ data: url === '/subscriptions'
    ? [{ id: 's3', business_id: 'b1', business_name: 'Cafe', status: 'active', plan_id: 'p-start', plan_name: 'Starter', billing_cycle: 'monthly', current_period_end: end, plan_pricing: { monthly: 999 } }]
    : url === '/plans' ? plans : {} }));
  api.post.mockResolvedValue({ data: { payment: { receipt_number: 'TSK/26-27/0001', period_end: '2027-01-26T00:00:00+00:00' } } });
  await act(async () => root.render(<SubscriptionsPage />));
  await act(async () => buttonIn(element, 'Record a payment').click());
  const dialog = document.querySelector('[data-testid="record-payment-dialog"]');
  expect(dialog.querySelector('#pay-amount').value).toBe('999');
  expect([...dialog.querySelectorAll('#pay-plan option')].map(o => o.textContent)).not.toContain('Free');
  expect(dialog.querySelector('[data-testid="paid-until-preview"]').textContent).toContain('26 Jan 2027');
  await act(async () => setField(dialog.querySelector('#pay-ref'), 'UTR998877'));
  await act(async () => buttonIn(dialog, 'Record payment').click());
  expect(api.post).toHaveBeenCalledWith('/subscriptions/s3/payments', expect.objectContaining({ amount: 999, method: 'upi', reference: 'UTR998877', plan_id: 'p-start', billing_cycle: 'monthly' }));
  const { toast } = require('sonner');
  expect(toast.success.mock.calls[0][0]).toContain('TSK/26-27/0001');
});

test('a restaurant awaiting payment shows what is owed, and nine rupees starts its trial', async () => {
  api.get.mockImplementation(url => Promise.resolve({ data: url === '/subscriptions'
    ? [{ id: 's7', business_id: 'b1', business_name: 'Cafe', status: 'pending_payment', plan_id: 'p-start', plan_name: 'Starter', plan_slug: 'starter', billing_cycle: 'monthly',
         awaiting_payment: { kind: 'trial', amount: 9 }, plan_pricing: { monthly: 999 } }]
    : url === '/plans' ? plans : {} }));
  api.post.mockResolvedValue({ data: { payment: { receipt_number: 'TSK/26-27/0002', purpose: 'access_fee', period_end: '2027-01-09T00:00:00+00:00' } } });
  await act(async () => root.render(<SubscriptionsPage />));
  expect(element.textContent).toContain('Awaiting payment');
  expect(element.textContent).toContain('POS closed. Waiting for ₹9 to start the trial');
  await act(async () => buttonIn(element, 'Record a payment').click());
  const dialog = document.querySelector('[data-testid="record-payment-dialog"]');
  expect(dialog.querySelector('#pay-amount').value).toBe('9');
  expect(dialog.querySelector('#pay-purpose').value).toBe('access_fee');
  expect(dialog.querySelector('[data-testid="paid-until-preview"]').textContent).toContain('the POS opens for Cafe and the trial runs until');
  await act(async () => setField(dialog.querySelector('#pay-amount'), '5'));
  expect(buttonIn(dialog, 'Record payment').disabled).toBe(true);
  await act(async () => setField(dialog.querySelector('#pay-purpose'), 'plan'));
  expect(dialog.querySelector('#pay-amount').value).toBe('999');
  await act(async () => setField(dialog.querySelector('#pay-purpose'), 'access_fee'));
  await act(async () => buttonIn(dialog, 'Record payment').click());
  expect(api.post).toHaveBeenCalledWith('/subscriptions/s7/payments', expect.objectContaining({ amount: 9, purpose: 'access_fee', plan_id: 'p-start' }));
  const { toast } = require('sonner');
  expect(toast.success.mock.calls[0][0]).toContain('The POS is open for Cafe');
});

test('auto-pay customers cannot have payments recorded by hand, and trials can be extended', async () => {
  api.get.mockImplementation(url => Promise.resolve({ data: url === '/subscriptions'
    ? [{ id: 's4', business_id: 'b1', business_name: 'Cafe', status: 'active', auto_pay: true, plan_pricing: {} },
       { id: 's5', business_id: 'b2', business_name: 'Dosa Hut', status: 'trial', trial_end: future, plan_pricing: {} }]
    : url === '/plans' ? plans : {} }));
  api.post.mockResolvedValue({ data: { trial_end: future } });
  await act(async () => root.render(<SubscriptionsPage />));
  expect([...element.querySelectorAll('button')].filter(b => b.textContent.trim() === 'Record a payment')).toHaveLength(1);
  expect(element.textContent).toContain('Trial ends');
  await act(async () => buttonIn(element, 'Extend trial').click());
  const dialog = document.querySelector('[data-testid="extend-trial-dialog"]');
  await act(async () => setField(dialog.querySelector('#trial-days'), '10'));
  await act(async () => buttonIn(dialog, 'Extend trial').click());
  expect(api.post).toHaveBeenCalledWith('/subscriptions/s5/extend-trial', { days: 10, reason: '' });
});

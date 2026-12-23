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
